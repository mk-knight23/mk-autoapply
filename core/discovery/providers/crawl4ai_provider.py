"""Optional Crawl4AI-inspired discovery provider (resource-aware multi-page crawling).

Decision (docs/DEPENDENCY-DECISIONS.md): adopt Crawl4AI's *architecture* — memory-adaptive
dispatching, bounded concurrency, streaming results, caching — without installing its
browser-backed crawler stack or letting it spawn its own browser pool.

This provider reuses MK AutoApply's own ``AdaptiveDispatcher`` (gated by the shared resource
governor) and browserless HTML/JSON fetching, so it stays safe on a 16 GB Mac and cannot
launch browsers outside the governor. Crawl4AI itself remains an optional, disabled-by-default
dependency; if it is ever installed and explicitly enabled (``MK_ENABLE_CRAWL4AI=1``) this
adapter still performs fetching/parsing through the controlled dispatcher.
"""

from __future__ import annotations

import importlib.util
import os
import time
from typing import Any, Callable

from core.discovery.dispatcher import AdaptiveDispatcher, DiscoveryProviderError, RetryableError
from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
    fetch_url_with_httpx,
)
from core.discovery.providers.scrapling_provider import ScraplingProvider, SelectorStore
from core.discovery.schema import NormalizedJob


class Crawl4AIProvider(DiscoveryProvider):
    capabilities = ProviderCapabilities(
        name="crawl4ai",
        version="1.0.0",
        kind="html",
        requires_browser=False,
        requires_auth=False,
        network=True,
        cost_per_request_usd=0.0,
        supports_adaptive_extraction=True,
        enabled_by_default=False,
        description="Multi-page browserless crawl via the resource-gated adaptive dispatcher (Crawl4AI principles, no extra browser pool).",
    )

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        store: SelectorStore | str | None = None,
        fetch: Callable[..., tuple[str, str]] | None = None,
        admission: Callable[[], bool] | None = None,
        max_concurrency: int = 3,
    ):
        self._enabled_override = enabled
        self.parser = ScraplingProvider(store=store)
        self._fetch = fetch or fetch_url_with_httpx
        self.admission = admission
        self.max_concurrency = max_concurrency

    def enabled(self) -> bool:
        if self._enabled_override is not None:
            return bool(self._enabled_override)
        return os.environ.get("MK_ENABLE_CRAWL4AI", "").strip().lower() in {"1", "true", "yes"}

    def available(self) -> tuple[bool, str]:
        if not self.enabled():
            return False, "disabled_by_default (set MK_ENABLE_CRAWL4AI=1 to enable)"
        ok, reason = self.parser.available()
        if not ok:
            return False, reason
        installed = importlib.util.find_spec("crawl4ai") is not None
        return True, "ready" + ("" if installed else " (crawl4ai package not installed; using local dispatcher)")

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        started = time.time()
        result = self._result(request, provider=self.capabilities.name, started=started)
        if not self.enabled():
            result.errors.append("provider_disabled")
            return result
        urls = [u for u in ([request.url] + list(request.extra.get("urls") or [])) if u]
        if not urls:
            result.errors.append("no_urls")
            return result
        profile = request.profile or "generic_job_cards"

        def worker(url: str) -> list[NormalizedJob]:
            html, _ctype = self._fetch(url, timeout=20.0, allow_local=request.allow_local)
            sub = DiscoveryRequest(
                kind="html_listing", url=url, base_url=url, profile=profile,
                max_items=request.max_items, allow_local=request.allow_local,
                extra={"html": html},
            )
            try:
                res = self.parser.discover(sub)
            except DiscoveryProviderError as exc:
                raise RetryableError(str(exc), retryable=exc.retryable)
            return res.jobs

        dispatcher = AdaptiveDispatcher(
            max_concurrency=min(self.max_concurrency, len(urls)),
            per_origin_concurrency=1,
            per_origin_min_interval_sec=0.5,
            max_attempts=2,
            backoff_sec=0.3,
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
