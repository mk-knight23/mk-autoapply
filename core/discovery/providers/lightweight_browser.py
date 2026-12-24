"""Lightweight-browser discovery provider (Lightpanda / Obscura / Moli over CDP).

Renders a public listing page in a qualified lightweight engine and extracts job cards via
``JOB_CARDS_JS`` — the same extraction used by the engine benchmark — then normalizes to
``NormalizedJob``. This is the consumer that lets a promoted engine actually serve the
browserless discovery layer.

Safety gates:
  * availability requires the engine binary AND the qualification gate
    (``benchmark_required`` by default; promoted via ``engine_admin.py promote`` or
    ``MK_ENABLE_<ENGINE>=1``);
  * public URLs only (SSRF guard; ``request.allow_local`` for local fixtures);
  * discovery only — no forms, no clicks, no submissions, no candidate data;
  * the engine process is always shut down (verified) at the end of a request.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from core.automation.engines.process_manager import resolve_engine_binary
from core.automation.registry import engine_qualification
from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
    is_public_http_url,
)
from core.discovery.schema import NormalizedJob, normalize_job

ENGINE_NAMES = ("lightpanda", "obscura", "moli")


class LightweightBrowserProvider(DiscoveryProvider):
    capabilities = ProviderCapabilities(
        name="lightweight_browser",
        version="lightpanda-1.0.10/obscura-0.2.9/moli-1.1.35",
        kind="browser",
        discovery=True,
        application=False,
        requires_browser=True,
        requires_auth=False,
        requires_credentials=False,
        network=True,
        cost_per_request_usd=0.0,
        supports_adaptive_extraction=False,
        enabled_by_default=False,
        description="Qualified lightweight headless engine (CDP) for JavaScript-rendered public job listings",
    )

    def __init__(self, engine_name: str | None = None, *, run_root: str | None = None,
                 qualification_fn: Any = None, engine_factory: Any = None,
                 admission: Any = None, max_concurrent: int | None = None,
                 capacity: Any = None):
        self.engine_name = engine_name or os.environ.get("MK_LIGHTWEIGHT_ENGINE", "lightpanda")
        self.run_root = run_root
        self._qualification_fn = qualification_fn or engine_qualification
        self._engine_factory = engine_factory
        # Shared resource-governor admission (same predicate used by the browserless dispatcher).
        self._admission = admission
        # Optional capacity callback: capacity(base) -> allowed concurrent engines under the
        # governor's current state (see ResourceGovernor.engine_limit).
        self._capacity = capacity
        try:
            env_cap = int(os.environ.get("MK_LIGHTWEIGHT_MAX_CONCURRENT", "2") or 2)
        except ValueError:
            env_cap = 2
        self.max_concurrent = max(1, int(max_concurrent if max_concurrent is not None else env_cap))
        self._active = 0
        self._lock = threading.Lock()

    def active_count(self) -> int:
        with self._lock:
            return self._active

    def effective_cap(self) -> int:
        cap = self.max_concurrent
        if self._capacity is not None:
            try:
                cap = min(cap, int(self._capacity(cap)))
            except Exception:
                pass
        return max(0, cap)

    def _try_acquire(self, cap: int | None = None) -> tuple[bool, str]:
        limit = self.max_concurrent if cap is None else int(cap)
        with self._lock:
            if self._active >= max(0, limit):
                return False, "max_concurrent_reached"
            self._active += 1
            return True, "acquired"

    def _release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)

    def available(self) -> tuple[bool, str]:
        name = self.engine_name
        if name not in ENGINE_NAMES:
            return False, f"unknown_engine:{name}"
        if resolve_engine_binary(name) is None:
            return False, "binary_not_installed"
        ok, why = self._qualification_fn(name)
        if not ok:
            return False, why
        return True, f"{name}:{why}"

    def _create_engine(self, request: DiscoveryRequest) -> Any:
        if self._engine_factory is not None:
            return self._engine_factory(self.engine_name)
        from core.automation.engines import create_engine

        kwargs: dict[str, Any] = {}
        if self.run_root:
            kwargs["run_root"] = self.run_root
        if request.allow_local:
            kwargs["allow_local"] = True
        return create_engine(self.engine_name, **kwargs)

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        """Run one lightweight-engine discovery request and record real execution metrics."""
        started = time.time()
        result = self._discover_impl(request)
        try:
            from core.automation import engine_metrics

            engine = str((result.stats or {}).get("engine") or self.engine_name)
            ms = (time.time() - started) * 1000.0
            engine_metrics.record_task(
                engine,
                "discovery",
                ok=bool(result.jobs) and not result.errors,
                ms=ms,
                fallback=bool((request.extra or {}).get("js_fallback")),
                error="; ".join(result.errors[:2]),
                mode=str((request.extra or {}).get("mode") or ""),
            )
        except Exception:  # noqa: BLE001 - metrics are additive
            pass
        return result

    def _discover_impl(self, request: DiscoveryRequest) -> DiscoveryResult:
        started = time.time()
        result = self._result(request, provider=self.capabilities.name, started=started)
        url = (request.url or "").strip()
        ok, reason = is_public_http_url(url, allow_local=request.allow_local)
        if not ok:
            result.errors.append(f"blocked_url:{reason}")
            result.elapsed_sec = time.time() - started
            return result
        avail, why = self.available()
        if not avail:
            result.errors.append(f"engine_unavailable:{why}")
            result.elapsed_sec = time.time() - started
            return result
        # Resource governor admission: never launch an engine while the host is throttled.
        if self._admission is not None:
            try:
                allowed = bool(self._admission())
            except Exception:
                allowed = True  # governor failure must not deadlock discovery
            if not allowed:
                result.errors.append("discovery_throttled:governor")
                result.elapsed_sec = time.time() - started
                return result
        cap = self.effective_cap()
        if cap <= 0:
            result.errors.append("discovery_throttled:engine_capacity")
            result.elapsed_sec = time.time() - started
            return result
        acquired, why_acq = self._try_acquire(cap)
        if not acquired:
            result.errors.append(f"discovery_throttled:{why_acq}")
            result.elapsed_sec = time.time() - started
            return result

        from core.automation.engines.base import GENERIC_LISTING_JS, JOB_CARDS_JS

        engine = None
        try:
            engine = self._create_engine(request)
            engine.initialize()
            engine.connect()
            page = engine.new_page()
            t_nav = time.perf_counter()
            engine.navigate(page, url, timeout=20.0)
            marker = str((request.extra or {}).get("marker") or "") or None
            engine.wait_for_ready(page, timeout=5.0, marker=marker)
            data = engine.evaluate_javascript(page, JOB_CARDS_JS) or {}
            cards = data.get("cards") or []
            extraction = "fixture_cards"
            if not cards:
                # Real career pages/boards do not use the fixture card classes: fall back to a
                # generic anchor-based job-link extractor before reporting zero jobs.
                generic = engine.evaluate_javascript(page, GENERIC_LISTING_JS) or {}
                gcards = generic.get("cards") or []
                if gcards:
                    cards = gcards
                    data["title"] = generic.get("title") or data.get("title")
                    data["href"] = generic.get("href") or data.get("href")
                    extraction = "generic_links"
            result.stats.update({
                "engine": self.engine_name,
                "navigate_sec": round(time.perf_counter() - t_nav, 3),
                "page_title": str(data.get("title") or "")[:200],
                "extraction": extraction,
            })
            closed = bool(data.get("closed")) or str(data.get("vacancy_status") or "") == "closed"
            if closed:
                result.stats["vacancy_status"] = "closed"
            from urllib.parse import urljoin

            for card in cards:
                raw = {
                    "title": card.get("title") or "",
                    "apply_url": urljoin(url, str(card.get("url") or url)),
                    "location": card.get("location") or "",
                    "requisition_id": card.get("job_id") or "",
                    "expired": closed,
                    "raw_meta": {"engine": self.engine_name, "engine_version": engine.capability.version,
                                 "source_url": url, "vacancy_status": "closed" if closed else "open"},
                }
                job = normalize_job(
                    raw,
                    provider=self.capabilities.name,
                    source_platform=self.engine_name,
                    default_company=str((request.extra or {}).get("company") or ""),
                    confidence=0.8,
                    base_url=url,
                )
                result.jobs.append(job)
            result.stats["cards_found"] = len(cards)
            result.stats["closed"] = closed
            result.stats["rss_mb"] = engine.get_resource_usage().get("rss_mb", 0.0)
            result.stats["launches"] = 1
        except Exception as exc:  # noqa: BLE001 - discovery must degrade cleanly
            result.errors.append(f"{type(exc).__name__}: {str(exc)[:200]}")
        finally:
            if engine is not None:
                try:
                    shutdown = engine.shutdown()
                    proc = shutdown.get("process") or {}
                    result.stats["shutdown"] = {
                        "graceful": bool(proc.get("graceful")),
                        "survived": bool(proc.get("survived")),
                        "sec": shutdown.get("shutdown_sec", 0.0),
                    }
                except Exception:
                    result.stats["shutdown"] = {"error": "shutdown_failed"}
            self._release()
        result.elapsed_sec = time.time() - started
        return result
