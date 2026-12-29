"""Tests for P2 adaptive engine routing: JS fallback, admission gate, concurrency cap."""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
import unittest
from unittest import mock
import urllib.request
from pathlib import Path

from core.automation.engines.process_manager import resolve_engine_binary
from core.discovery.manager import DiscoveryManager
from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
)
from core.discovery.providers.lightweight_browser import LightweightBrowserProvider
from core.discovery.providers.registry import ProviderRegistry
from core.discovery.schema import NormalizedJob

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "engines"


class StubProvider(DiscoveryProvider):
    """Minimal provider double: returns N jobs, optionally errors or raises."""

    def __init__(self, name: str, *, jobs: int = 0, available: bool = True,
                 reason: str = "ok", error: str | None = None, errors: list[str] | None = None):
        self.capabilities = ProviderCapabilities(name=name, version="test", kind="html", discovery=True)
        self._jobs = jobs
        self._available = available
        self._reason = reason
        self._error = error
        self._errors = list(errors or [])
        self.calls = 0

    def available(self) -> tuple[bool, str]:
        return self._available, (self._reason if self._available else self._reason)

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        self.calls += 1
        if self._error:
            raise RuntimeError(self._error)
        res = DiscoveryResult(provider=self.capabilities.name)
        res.errors.extend(self._errors)
        for i in range(self._jobs):
            res.jobs.append(NormalizedJob(title=f"{self.capabilities.name} job {i}",
                                          apply_url=f"https://careers.example.com/{self.capabilities.name}/{i}"))
        return res


def _registry(**providers) -> ProviderRegistry:
    return ProviderRegistry(providers={p.capabilities.name: p for p in providers.values()})


class AdaptiveRoutingTests(unittest.TestCase):
    def _request(self, **extra):
        return DiscoveryRequest(kind="html_listing", url="https://careers.example.com/careers",
                                base_url="https://careers.example.com/careers",
                                extra={"html": "<html><body>shell</body></html>", **extra})

    def test_falls_back_to_lightweight_when_browserless_returns_no_jobs(self):
        scrapling = StubProvider("scrapling", jobs=0)
        lightweight = StubProvider("lightweight_browser", jobs=2)
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "decisions.jsonl"
            manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight),
                                       decision_log=log)
            result, record = manager.discover(self._request())
            self.assertEqual(result.provider, "lightweight_browser")
            self.assertEqual(len(result.jobs), 2)
            self.assertEqual(record["selected_provider"], "scrapling")
            self.assertEqual(record["provider"], "lightweight_browser")
            self.assertEqual(record["fallback_from"], "scrapling")
            self.assertEqual(record["fallback_reason"], "no_jobs_from_browserless")
            self.assertEqual(record["fallback_jobs"], 2)
            self.assertEqual(scrapling.calls, 1)
            self.assertEqual(lightweight.calls, 1)
            row = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
            self.assertEqual(row["fallback_provider"], "lightweight_browser")

    def test_no_fallback_when_browserless_returns_jobs(self):
        scrapling = StubProvider("scrapling", jobs=3)
        lightweight = StubProvider("lightweight_browser", jobs=2)
        manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight))
        result, record = manager.discover(self._request())
        self.assertEqual(result.provider, "scrapling")
        self.assertEqual(len(result.jobs), 3)
        self.assertNotIn("fallback_from", record)
        self.assertEqual(lightweight.calls, 0)

    def test_fallback_on_browserless_provider_exception(self):
        scrapling = StubProvider("scrapling", error="listing extraction failed")
        lightweight = StubProvider("lightweight_browser", jobs=2)
        manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight))
        result, record = manager.discover(self._request())
        self.assertEqual(result.provider, "lightweight_browser")
        self.assertEqual(len(result.jobs), 2)
        self.assertTrue(record["fallback_reason"].startswith("browserless_errors:"))

    def test_fallback_can_be_disabled_per_request(self):
        scrapling = StubProvider("scrapling", jobs=0)
        lightweight = StubProvider("lightweight_browser", jobs=2)
        manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight))
        result, record = manager.discover(self._request(js_fallback=False))
        self.assertEqual(result.provider, "scrapling")
        self.assertEqual(len(result.jobs), 0)
        self.assertEqual(record.get("fallback_skipped"), "disabled_by_request")
        self.assertEqual(lightweight.calls, 0)

    def test_fallback_skipped_when_engine_not_qualified(self):
        scrapling = StubProvider("scrapling", jobs=0)
        lightweight = StubProvider("lightweight_browser", jobs=2, available=False, reason="benchmark_required")
        manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight))
        result, record = manager.discover(self._request())
        self.assertEqual(result.provider, "scrapling")
        self.assertEqual(record.get("fallback_skipped"), "benchmark_required")
        self.assertEqual(lightweight.calls, 0)

    def test_select_uses_lightweight_when_browserless_unavailable(self):
        scrapling = StubProvider("scrapling", available=False, reason="scrapling_unavailable")
        lightweight = StubProvider("lightweight_browser", available=True)
        manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight))
        prov, why = manager.select(self._request())
        self.assertEqual(prov.capabilities.name, "lightweight_browser")
        self.assertIn("scrapling:scrapling_unavailable", why)
        self.assertIn("lightweight_browser:ok", why)

    def test_explicit_provider_never_falls_back(self):
        scrapling = StubProvider("scrapling", jobs=0)
        lightweight = StubProvider("lightweight_browser", jobs=2)
        manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight))
        result, record = manager.discover(self._request(), provider="scrapling")
        self.assertEqual(result.provider, "scrapling")
        self.assertNotIn("fallback_from", record)
        self.assertEqual(lightweight.calls, 0)


class LightweightAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("core.discovery.providers.lightweight_browser.resolve_engine_binary",
                                     return_value="/fixture/lightpanda"))

    class _StubEngine:
        from core.automation.engines.base import EngineCapability as _Cap
        capability = _Cap(engine="lightpanda", version="1.0.10", supports_javascript=True)

        def initialize(self): return None
        def connect(self): return None
        def new_page(self): return object()
        def navigate(self, page, url, timeout=15.0): return None
        def wait_for_ready(self, page, *, timeout=5.0, marker=None): return True

        def evaluate_javascript(self, page, expr):
            return {"title": "t", "cards": [{"job_id": "J1", "title": "AI Engineer",
                                             "location": "Remote", "url": "/jobs/j1"}],
                    "closed": False, "vacancy_status": ""}

        def get_resource_usage(self): return {"rss_mb": 30.0}
        def shutdown(self): return {"shutdown_sec": 0.1, "process": {"graceful": True, "survived": False}}

    def _provider(self, admission, max_concurrent=2):
        created = []

        def factory(name):
            created.append(name)
            return self._StubEngine()

        prov = LightweightBrowserProvider(engine_name="lightpanda",
                                          qualification_fn=lambda n: (True, "promoted:1.0.10"),
                                          engine_factory=factory, admission=admission,
                                          max_concurrent=max_concurrent)
        return prov, created

    def test_governor_denial_blocks_engine_launch(self):
        prov, created = self._provider(admission=lambda: False)
        res = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/jobs"))
        self.assertEqual(res.jobs, [])
        self.assertEqual(res.errors, ["discovery_throttled:governor"])
        self.assertEqual(created, [])
        self.assertEqual(prov.active_count(), 0)

    def test_concurrency_cap_rejects_second_worker(self):
        prov, created = self._provider(admission=lambda: True, max_concurrent=1)
        ok, _ = prov._try_acquire()
        self.assertTrue(ok)
        try:
            res = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/jobs"))
            self.assertEqual(res.jobs, [])
            self.assertEqual(res.errors, ["discovery_throttled:max_concurrent_reached"])
            self.assertEqual(created, [])
        finally:
            prov._release()
        self.assertEqual(prov.active_count(), 0)
        res2 = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/jobs"))
        self.assertEqual(len(res2.jobs), 1)
        self.assertEqual(prov.active_count(), 0)

    def test_slot_released_after_engine_failure(self):
        class Boom(self._StubEngine):
            def initialize(self):
                raise RuntimeError("engine failed to start")

        prov = LightweightBrowserProvider(engine_name="lightpanda",
                                          qualification_fn=lambda n: (True, "promoted"),
                                          engine_factory=lambda name: Boom(),
                                          admission=lambda: True, max_concurrent=1)
        res = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/jobs"))
        self.assertEqual(res.jobs, [])
        self.assertTrue(any("RuntimeError" in e for e in res.errors))
        self.assertEqual(prov.active_count(), 0)


class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].lstrip("/") or "static_board.html"
        target = (FIXTURES / path).resolve()
        if not str(target).startswith(str(FIXTURES.resolve())) or not target.is_file():
            self.send_response(404)
            self.end_headers()
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@unittest.skipUnless(resolve_engine_binary("lightpanda") is not None, "lightpanda not installed")
class LiveAdaptiveFallbackTests(unittest.TestCase):
    def test_scrapling_misses_js_page_then_lightpanda_extracts(self):
        from core.discovery.providers.scrapling_provider import ScraplingProvider, SelectorStore

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            with urllib.request.urlopen(base + "/dynamic_hydrate.html", timeout=5) as resp:
                raw_html = resp.read().decode("utf-8")
            with tempfile.TemporaryDirectory() as tmp:
                store = SelectorStore(Path(tmp) / "selectors.json")
                scrapling = ScraplingProvider(store=store)
                lightweight = LightweightBrowserProvider(
                    engine_name="lightpanda",
                    qualification_fn=lambda n: (True, "promoted:1.0.10"),
                    run_root=str(Path(tmp) / "run"),
                    admission=lambda: True,
                )
                manager = DiscoveryManager(_registry(scrapling=scrapling, lightweight_browser=lightweight),
                                           decision_log=Path(tmp) / "decisions.jsonl")
                result, record = manager.discover(DiscoveryRequest(
                    kind="html_listing", url=base + "/dynamic_hydrate.html",
                    base_url=base + "/dynamic_hydrate.html", allow_local=True,
                    extra={"html": raw_html, "marker": "window.__HYDRATED__"}))
            self.assertEqual(result.provider, "lightweight_browser")
            self.assertEqual([j.title for j in result.jobs],
                             ["AI Engineer", "Senior Data Engineer", "Cloud Support Engineer", "Machine Learning Engineer"])
            self.assertEqual(record["selected_provider"], "scrapling")
            self.assertIn("fallback_from", record)
            self.assertEqual(record["fallback_jobs"], 4)
            self.assertEqual(result.stats.get("engine"), "lightpanda")
            self.assertFalse(result.stats["shutdown"]["survived"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
