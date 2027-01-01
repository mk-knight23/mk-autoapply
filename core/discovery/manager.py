"""Discovery manager: chooses a provider, runs discovery, optionally ingests the shared catalog.

Adaptive engine routing (P2): for ``html_listing`` requests the manager tries the browserless
providers first and, when they produce no jobs (JS-rendered listing, selector miss, provider
error), falls back to the qualified lightweight engine provider (``lightweight_browser``,
e.g. Lightpanda) once — never to a candidate Chrome, never for authenticated pages. The
fallback is recorded in the decision log (``fallback_from``/``fallback_reason``/``fallback_jobs``)
and can be disabled per request with ``extra={"js_fallback": False}``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from core.discovery import catalog
from core.discovery.providers.base import DiscoveryProvider, DiscoveryRequest, DiscoveryResult
from core.discovery.providers.registry import ProviderRegistry

# Provider preference by request kind (cheapest/most structured first).
KIND_PREFERENCE: dict[str, list[str]] = {
    "ats_boards": ["official_ats", "httpx"],
    "json_feed": ["httpx"],
    "html_listing": ["scrapling", "crawl4ai", "lightweight_browser"],
    "site_map": ["firecrawl"],
    "browser_listing": ["lightweight_browser"],
}

JS_FALLBACK_PROVIDER = "lightweight_browser"


class DiscoveryManager:
    """Runs one discovery request through the best available provider and records the decision."""

    def __init__(
        self,
        registry: ProviderRegistry | None = None,
        *,
        decision_log: str | Path | None = None,
    ):
        self.registry = registry or ProviderRegistry()
        self.decision_log = Path(decision_log) if decision_log else None

    def select(self, request: DiscoveryRequest) -> tuple[DiscoveryProvider, str]:
        preference = KIND_PREFERENCE.get(request.kind, [])
        tried: list[str] = []
        for name in preference:
            try:
                provider = self.registry.get(name)
            except KeyError:
                continue
            ok, reason = provider.available()
            tried.append(f"{name}:{'ok' if ok else reason}")
            if ok:
                return provider, "; ".join(tried)
        raise RuntimeError(f"no available discovery provider for kind={request.kind!r} ({'; '.join(tried)})")

    # -- adaptive JS fallback --------------------------------------------------------
    def _js_fallback(self, request: DiscoveryRequest, primary: DiscoveryResult,
                     primary_name: str) -> tuple[DiscoveryResult | None, dict[str, Any]]:
        """Try the qualified lightweight engine once when browserless extraction is empty."""
        if request.kind != "html_listing":
            return None, {}
        if (request.extra or {}).get("js_fallback") is False:
            return None, {"fallback_skipped": "disabled_by_request"}
        if primary.jobs:
            return None, {}
        if not str(request.url or "").strip():
            return None, {"fallback_skipped": "no_url"}
        try:
            fb_provider = self.registry.get(JS_FALLBACK_PROVIDER)
        except KeyError:
            return None, {"fallback_skipped": "fallback_provider_not_registered"}
        if fb_provider.capabilities.name == primary_name:
            return None, {}
        ok, reason = fb_provider.available()
        if not ok:
            return None, {"fallback_skipped": reason}
        fb_request = DiscoveryRequest(
            kind="browser_listing",
            url=request.url,
            base_url=request.base_url,
            profile=request.profile,
            title_keywords=request.title_keywords,
            max_items=request.max_items,
            allow_local=request.allow_local,
            extra={k: v for k, v in (request.extra or {}).items() if k not in {"html"}},
        )
        try:
            fb_result = fb_provider.discover(fb_request)
        except Exception as exc:  # noqa: BLE001 - fallback must never crash the manager
            fb_result = DiscoveryResult(provider=fb_provider.capabilities.name,
                                        errors=[f"{type(exc).__name__}: {str(exc)[:200]}"])
        return fb_result, {}

    def discover(self, request: DiscoveryRequest, *, provider: str | None = None) -> tuple[DiscoveryResult, dict[str, Any]]:
        started = time.time()
        if provider:
            p = self.registry.get(provider)
            ok, reason = p.available()
            if not ok:
                raise RuntimeError(f"provider {provider!r} unavailable: {reason}")
            selection = f"explicit:{provider}"
        else:
            p, selection = self.select(request)
        effective_request = request
        if (
            request.kind == "html_listing"
            and p.capabilities.name == "scrapling"
            and str(request.url or "").strip()
            and not str((request.extra or {}).get("html") or "").strip()
        ):
            try:
                from core.discovery.http_cache import cached_get

                fetched = cached_get(
                    request.url,
                    allow_local=request.allow_local,
                    ttl_sec=180.0,
                    use_cache=True,
                )
                if 200 <= fetched.status_code < 400 and fetched.text:
                    extra_copy = dict(request.extra or {})
                    extra_copy["html"] = fetched.text
                    effective_request = DiscoveryRequest(
                        kind=request.kind,
                        url=request.url,
                        boards=request.boards,
                        title_keywords=request.title_keywords,
                        profile=request.profile,
                        base_url=request.base_url or fetched.url or request.url,
                        max_items=request.max_items,
                        allow_local=request.allow_local,
                        extra=extra_copy,
                    )
            except Exception:
                pass
        try:
            result = p.discover(effective_request)
        except Exception as exc:  # noqa: BLE001 - record provider failures instead of crashing the caller
            result = DiscoveryResult(provider=p.capabilities.name,
                                     errors=[f"{type(exc).__name__}: {str(exc)[:200]}"])
        record = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "kind": request.kind,
            "provider": p.capabilities.name,
            "selected_provider": p.capabilities.name,
            "selection": selection,
            "jobs": len(result.jobs),
            "errors": len(result.errors),
            "elapsed_sec": round(time.time() - started, 3),
        }
        if provider is None:
            fb_result, info = self._js_fallback(request, result, p.capabilities.name)
            if fb_result is not None:
                record["fallback_from"] = p.capabilities.name
                record["fallback_reason"] = ("browserless_errors:" + ",".join(result.errors[:2])
                                             if result.errors else "no_jobs_from_browserless")
                record["fallback_provider"] = fb_result.provider
                record["fallback_jobs"] = len(fb_result.jobs)
                if fb_result.jobs:
                    result = fb_result
                    record["provider"] = fb_result.provider
                    record["jobs"] = len(fb_result.jobs)
                    record["errors"] = len(fb_result.errors)
                elif fb_result.errors:
                    record["fallback_errors"] = list(fb_result.errors)[:3]
            elif info:
                record.update(info)
        record["elapsed_sec"] = round(time.time() - started, 3)
        self._log_decision(record)
        return result, record

    def discover_and_ingest(
        self,
        request: DiscoveryRequest,
        candidate_registry: Any,
        *,
        provider: str | None = None,
    ) -> dict[str, Any]:
        """Discover then validate/dedupe/ingest into the canonical shared catalog."""
        result, record = self.discover(request, provider=provider)
        summary = catalog.ingest_jobs(candidate_registry, result.jobs, provider=result.provider, run_stats=result.stats)
        out = dict(record)
        out["catalog"] = summary
        out["errors"] = list(result.errors)
        return out

    def _log_decision(self, record: dict[str, Any]) -> None:
        if not self.decision_log:
            return
        try:
            self.decision_log.parent.mkdir(parents=True, exist_ok=True)
            with self.decision_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass
