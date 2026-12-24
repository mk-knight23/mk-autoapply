"""Browserless HTTP discovery provider (httpx, requests fallback) for public JSON job feeds.

Handles public feeds that expose job arrays (``{"jobs": [...]}`` / ``[...]`` / ``{"results": [...]}``)
and small public pages; HTML listing extraction is delegated to the Scrapling provider. No
browser, no credentials, SSRF-guarded, bounded by the adaptive dispatcher.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from core.discovery.dispatcher import (
    AdaptiveDispatcher,
    PermanentError,
    RateLimitError,
    RetryableError,
)
from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
    is_public_http_url,
)
from core.discovery.schema import NormalizedJob, normalize_job

_LIST_KEYS = ("jobs", "results", "items", "data", "postings", "vacancies")


class HttpxProvider(DiscoveryProvider):
    capabilities = ProviderCapabilities(
        name="httpx",
        version="1.0.0",
        kind="http",
        requires_browser=False,
        requires_auth=False,
        network=True,
        enabled_by_default=True,
        description="Public JSON job feeds fetched with httpx (browserless, no credentials).",
    )

    def __init__(
        self,
        *,
        fetcher: Callable[..., tuple[str, str]] | None = None,
        timeout: float = 20.0,
        admission: Callable[[], bool] | None = None,
    ):
        self._fetcher = fetcher
        self.timeout = timeout
        self.admission = admission

    def available(self) -> tuple[bool, str]:
        for mod in ("httpx", "requests"):
            try:
                __import__(mod)
                return True, f"ready ({mod})"
            except Exception:
                continue
        return False, "no_http_client_installed"

    def _fetch(self, url: str, *, allow_local: bool) -> str:
        if self._fetcher is not None:
            text, _ctype = self._fetcher(url, timeout=self.timeout, allow_local=allow_local)
            return text
        from core.discovery.providers.base import fetch_url_with_httpx

        try:
            text, _ctype = fetch_url_with_httpx(url, timeout=self.timeout, allow_local=allow_local)
            return text
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (429, 503):
                raise RateLimitError(f"http_{status}", status=int(status)) from exc
            if status is not None and 400 <= int(status) < 500:
                raise PermanentError(f"http_{status}", status=int(status)) from exc
            raise RetryableError(str(exc), retryable=True) from exc

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        started = time.time()
        result = self._result(request, provider=self.capabilities.name, started=started)
        urls = [u for u in ([request.url] + list(request.extra.get("urls") or [])) if u]
        if not urls:
            result.errors.append("no_urls")
            return result
        if request.kind not in {"json_feed", "html_listing"}:
            result.errors.append(f"unsupported_kind:{request.kind}")
            return result

        def worker(url: str) -> list[NormalizedJob]:
            ok, reason = is_public_http_url(url, allow_local=request.allow_local)
            if not ok:
                raise PermanentError(f"blocked_url:{reason}")
            text = self._fetch(url, allow_local=request.allow_local)
            if request.kind == "html_listing":
                # HTML extraction belongs to the Scrapling provider; hand off the fetched HTML.
                return []
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise PermanentError(f"invalid_json: {exc.msg}") from exc
            rows: list[Any] = []
            if isinstance(payload, list):
                rows = payload
            elif isinstance(payload, dict):
                for key in _LIST_KEYS:
                    if isinstance(payload.get(key), list):
                        rows = payload[key]
                        break
            jobs: list[NormalizedJob] = []
            for row in rows[: request.max_items]:
                if not isinstance(row, dict):
                    continue
                job = normalize_job(
                    row,
                    provider=self.capabilities.name,
                    source_platform=request.extra.get("source_platform") or "http_feed",
                    confidence=0.9,
                    base_url=request.base_url or url,
                )
                if job.title and job.apply_url:
                    jobs.append(job)
            return jobs

        dispatcher = AdaptiveDispatcher(
            max_concurrency=min(4, len(urls)),
            per_origin_concurrency=1,
            per_origin_min_interval_sec=0.25,
            max_attempts=2,
            backoff_sec=0.3,
            rate_limit_cooldown_sec=5.0,
            admission=self.admission,
        )
        outcomes, dstats = dispatcher.run(urls, worker)
        seen: set[str] = set()
        for outcome in outcomes:
            if not outcome.ok:
                result.errors.append(f"{outcome.item}: {outcome.error}")
                continue
            for job in outcome.result or []:
                if job.job_key in seen:
                    continue
                seen.add(job.job_key)
                result.jobs.append(job)
        result.stats = {"urls": len(urls), "jobs": len(result.jobs), "dispatcher": dstats.to_dict()}
        result.elapsed_sec = time.time() - started
        return result
