"""Tests for lightweight browser engines, process ownership and registry gating.

Unit tests always run. Real-engine tests are skipped cleanly when the pinned binaries are not
installed under ``~/.mk-autoapply-eval/engines`` (or ``MK_ENGINE_DIR``). They use only local
fixtures served on 127.0.0.1 and never touch candidate profiles or third-party sites.
"""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

from core.automation.capabilities import ENGINE_CATALOG, TASK_DISCOVER, TASK_PREPARE
from core.automation.engines.base import (
    CapabilityError,
    EngineCapability,
    JOB_CARDS_JS,
)
from core.automation.engines.process_manager import (
    BrowserProcessManager,
    ManagedProcess,
    resolve_engine_binary,
)
from core.automation.registry import (
    BENCHMARK_REQUIRED_ENGINES,
    EngineRegistry,
    engine_qualification,
)
from core.automation.router import AutomationRouter

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "engines"


class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].lstrip("/") or "static_board.html"
        target = (FIXTURES / path).resolve()
        if not str(target).startswith(str(FIXTURES.resolve())) or not target.is_file():
            self.send_response(404)
            self.end_headers()
            return
        body = target.read_bytes()
        ctype = "application/json" if target.suffix == ".json" else "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


class CapabilityPolicyTests(unittest.TestCase):
    def test_catalog_marks_lightweight_engines_discovery_only(self):
        for name in ("lightpanda", "obscura", "moli"):
            caps = ENGINE_CATALOG[name]
            self.assertTrue(caps.discovery, name)
            self.assertFalse(caps.application, name)
            self.assertTrue(caps.requires_browser, name)

    def test_high_risk_capabilities_default_false(self):
        from core.automation.engines.lightpanda import LIGHTPANDA_CAPABILITY
        from core.automation.engines.moli import MOLI_CAPABILITY
        from core.automation.engines.obscura import OBSCURA_CAPABILITY

        for cap in (LIGHTPANDA_CAPABILITY, OBSCURA_CAPABILITY, MOLI_CAPABILITY):
            self.assertFalse(cap.supports_authenticated_sessions, cap.engine)
            self.assertFalse(cap.supports_final_submission, cap.engine)
            self.assertFalse(cap.supports_file_upload, cap.engine)
            self.assertFalse(cap.application_allowed, cap.engine)
            self.assertTrue(cap.supports_cdp, cap.engine)
            self.assertTrue(cap.supports_javascript, cap.engine)

    def test_unsupported_operation_raises_capability_error(self):
        from core.automation.engines.lightpanda import LightpandaEngine

        # Build instance without launching: only the capability gate is exercised.
        eng = object.__new__(LightpandaEngine)
        eng.name = "lightpanda"
        eng.capability = EngineCapability(engine="lightpanda", supports_javascript=True)
        with self.assertRaises(CapabilityError) as ctx:
            eng.fill_field(None, "#x", "y")
        self.assertIn("supports_dynamic_forms", str(ctx.exception))
        with self.assertRaises(CapabilityError):
            eng.upload_file(None, "#cv", "/tmp/x.pdf")
        self.assertEqual(eng.get_capabilities().engine, "lightpanda")


class RegistryGateTests(unittest.TestCase):
    def _reg(self, enabled: bool):
        names = tuple(BENCHMARK_REQUIRED_ENGINES)
        probes = {name: (lambda: (True, "/fake/bin")) for name in names}
        enabled_fn = lambda name: (enabled, "enabled_by_env" if enabled else "benchmark_required")  # noqa: E731
        return EngineRegistry(probes=probes, enabled_fn=enabled_fn)

    def test_installed_but_benchmark_required_is_not_routable(self):
        reg = self._reg(enabled=False)
        for name in BENCHMARK_REQUIRED_ENGINES:
            st = reg.status(name)
            self.assertTrue(st.installed, name)
            self.assertFalse(st.available, name)
            self.assertEqual(st.reason, "benchmark_required")
        router = AutomationRouter(engines=reg)
        self.assertNotIn(router.route(TASK_DISCOVER).engine, BENCHMARK_REQUIRED_ENGINES)

    def test_enabled_engine_becomes_routable_for_discovery_only(self):
        reg = self._reg(enabled=True)
        router = AutomationRouter(engines=reg, discovery_priority=("lightpanda", "human_review"),
                                   application_priority=("lightpanda", "human_review"))
        d = router.route(TASK_DISCOVER)
        self.assertEqual(d.engine, "lightpanda")
        # application route must never pick a discovery-only engine
        a = router.route(TASK_PREPARE, {"candidate_id": "MK-0003", "browser_allowed": True})
        self.assertEqual(a.engine, "human_review")

    def test_qualification_file_promotes_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "qualification.json"
            path.write_text(json.dumps({"lightpanda": {"status": "promoted", "version": "1.0.10"}}))
            old = os.environ.get("MK_ENGINE_QUALIFICATION")
            os.environ["MK_ENGINE_QUALIFICATION"] = str(path)
            try:
                ok, why = engine_qualification("lightpanda")
                self.assertTrue(ok)
                self.assertEqual(why, "promoted:1.0.10")
                ok2, why2 = engine_qualification("obscura")
                self.assertFalse(ok2)
                self.assertEqual(why2, "benchmark_required")
            finally:
                if old is None:
                    os.environ.pop("MK_ENGINE_QUALIFICATION", None)
                else:
                    os.environ["MK_ENGINE_QUALIFICATION"] = old


@unittest.skipUnless(os.environ.get("MK_ENGINE_TESTS", "1") == "1", "engine tests disabled")
class LightweightDiscoveryProviderTests(unittest.TestCase):
    """Discovery provider gates and normalization (unit + local-fixture live run)."""

    class _StubEngine:
        capability = EngineCapability(engine="lightpanda", version="1.0.10", supports_javascript=True)

        def __init__(self):
            self.shutdown_called = False

        def initialize(self):
            return None

        def connect(self):
            return None

        def new_page(self):
            return object()

        def navigate(self, page, url, timeout=15.0):
            self.url = url

        def wait_for_ready(self, page, *, timeout=5.0, marker=None):
            return True

        def evaluate_javascript(self, page, expr):
            return {
                "title": "Careers — Hydrate Fixture",
                "cards": [
                    {"job_id": "HY-2001", "title": "AI Engineer", "location": "Remote - India", "url": "/jobs/hy-2001"},
                    {"job_id": "HY-2002", "title": "Senior Data Engineer", "location": "Pune, India", "url": "/jobs/hy-2002"},
                ],
                "closed": False,
                "vacancy_status": "",
            }

        def get_resource_usage(self):
            return {"rss_mb": 31.5}

        def shutdown(self):
            self.shutdown_called = True
            return {"shutdown_sec": 0.05, "process": {"graceful": True, "survived": False}}

    def test_missing_binary_remains_unavailable(self):
        from core.discovery.providers.lightweight_browser import LightweightBrowserProvider

        with mock.patch("core.discovery.providers.lightweight_browser.resolve_engine_binary", return_value=None):
            provider = LightweightBrowserProvider(engine_name="lightpanda", qualification_fn=lambda n: (True, "promoted"))
            self.assertEqual(provider.available(), (False, "binary_not_installed"))

    def test_provider_disabled_until_qualified(self):
        self.enterContext(mock.patch("core.discovery.providers.lightweight_browser.resolve_engine_binary",
                                     return_value="/fixture/lightpanda"))
        from core.discovery.providers.base import DiscoveryRequest
        from core.discovery.providers.lightweight_browser import LightweightBrowserProvider

        prov = LightweightBrowserProvider(engine_name="lightpanda", qualification_fn=lambda n: (False, "benchmark_required"),
                                          engine_factory=lambda n: self._StubEngine())
        ok, why = prov.available()
        self.assertFalse(ok)
        self.assertEqual(why, "benchmark_required")
        res = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/jobs", allow_local=True))
        self.assertEqual(res.jobs, [])
        self.assertTrue(res.errors and res.errors[0].startswith("engine_unavailable:"))

    def test_provider_extracts_and_normalizes_jobs(self):
        self.enterContext(mock.patch("core.discovery.providers.lightweight_browser.resolve_engine_binary",
                                     return_value="/fixture/lightpanda"))
        from core.discovery.providers.base import DiscoveryRequest
        from core.discovery.providers.lightweight_browser import LightweightBrowserProvider

        stub = self._StubEngine()
        prov = LightweightBrowserProvider(engine_name="lightpanda", qualification_fn=lambda n: (True, "promoted:1.0.10"),
                                          engine_factory=lambda n: stub)
        self.assertTrue(prov.available()[0])
        res = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/careers", allow_local=True))
        self.assertEqual(res.errors, [])
        self.assertEqual(len(res.jobs), 2)
        first = res.jobs[0]
        self.assertEqual(first.title, "AI Engineer")
        self.assertEqual(first.apply_url, "https://careers.example.com/jobs/hy-2001")
        self.assertEqual(first.requisition_id, "HY-2001")
        self.assertEqual(first.source_platform, "lightpanda")
        self.assertEqual(first.source_provider, "lightweight_browser")
        self.assertTrue(stub.shutdown_called)
        self.assertEqual(res.stats["cards_found"], 2)
        self.assertTrue(res.stats["shutdown"]["graceful"])

    def test_provider_blocks_private_url(self):
        self.enterContext(mock.patch("core.discovery.providers.lightweight_browser.resolve_engine_binary",
                                     return_value="/fixture/lightpanda"))
        from core.discovery.providers.base import DiscoveryRequest
        from core.discovery.providers.lightweight_browser import LightweightBrowserProvider

        prov = LightweightBrowserProvider(engine_name="lightpanda", qualification_fn=lambda n: (True, "promoted"),
                                          engine_factory=lambda n: self._StubEngine())
        res = prov.discover(DiscoveryRequest(kind="browser_listing", url="http://127.0.0.1:8080/jobs"))
        self.assertEqual(res.jobs, [])
        self.assertTrue(res.errors[0].startswith("blocked_url:"))

    def test_provider_live_fixture_with_real_engine(self):
        if not _engine_available("lightpanda"):
            self.skipTest("lightpanda not installed")
        from core.discovery.providers.base import DiscoveryRequest
        from core.discovery.providers.lightweight_browser import LightweightBrowserProvider

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            with tempfile.TemporaryDirectory() as tmp:
                prov = LightweightBrowserProvider(engine_name="lightpanda",
                                                  qualification_fn=lambda n: (True, "promoted:1.0.10"),
                                                  run_root=tmp)
                res = prov.discover(DiscoveryRequest(kind="browser_listing", url=base + "/dynamic_hydrate.html",
                                                     allow_local=True, extra={"marker": "window.__HYDRATED__"}))
            self.assertEqual(res.errors, [])
            self.assertEqual(len(res.jobs), 4)
            self.assertEqual([j.title for j in res.jobs], ["AI Engineer", "Senior Data Engineer", "Cloud Support Engineer", "Machine Learning Engineer"])
            self.assertEqual(res.stats["engine"], "lightpanda")
            self.assertFalse(res.stats["shutdown"]["survived"])
        finally:
            srv.shutdown()
            srv.server_close()


class ProcessManagerTests(unittest.TestCase):
    def test_allocate_port_skips_blocked_and_registered(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = BrowserProcessManager(root=tmp, blocked_ports=(9300, 9301), port_range=(9300, 9310))
            port = mgr.allocate_port()
            self.assertGreaterEqual(port, 9302)
            mgr.register(ManagedProcess(name="x", pid=os.getpid(), port=port, exe=sys.executable,
                                        start_token=""))
            port2 = mgr.allocate_port()
            self.assertNotEqual(port, port2)

    def test_blocked_candidate_port_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = BrowserProcessManager(root=tmp)
            with self.assertRaises(ValueError):
                mgr.register(ManagedProcess(name="x", pid=os.getpid(), port=9222, exe=sys.executable))

    def test_shutdown_never_signals_unowned_process(self):
        proc = subprocess.Popen(["sleep", "30"])
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mgr = BrowserProcessManager(root=tmp)
                managed = ManagedProcess(name="fake", pid=proc.pid, port=9399, exe="/nonexistent/other-binary")
                result = mgr.shutdown(managed)
                self.assertEqual(result.get("reason"), "exe_mismatch_not_signaled")
                self.assertIsNone(proc.poll(), "shutdown must not signal a process whose exe does not match")
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_unverifiable_cmdline_is_never_signalled(self):
        from core.automation.engines import process_manager as pm

        proc = subprocess.Popen(["sleep", "30"])
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mgr = pm.BrowserProcessManager(root=tmp)
                managed = pm.ManagedProcess(name="fake", pid=proc.pid, port=9397, exe="/nonexistent/other-binary")
                with mock.patch.object(pm, "_process_cmdline", return_value=""):
                    result = mgr.shutdown(managed)
                self.assertEqual(result.get("reason"), "exe_unverifiable_not_signaled")
                self.assertIsNone(proc.poll(), "unknown ownership must never signal the pid")
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_process_cmdline_reads_current_process(self):
        from core.automation.engines.process_manager import _process_cmdline

        self.assertTrue(_process_cmdline(os.getpid()))

    def test_register_prunes_dead_pids(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = BrowserProcessManager(root=tmp)
            dead = subprocess.Popen(["true"])
            dead.wait(timeout=5)
            mgr.register(ManagedProcess(name="dead", pid=dead.pid, port=9398, exe="/bin/true", start_token="0"))
            live = mgr.list_processes()
            self.assertEqual([p for p in live if p.pid == dead.pid], [])

    def test_resolve_binary_returns_none_for_missing_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("MK_ENGINE_DIR")
            os.environ["MK_ENGINE_DIR"] = tmp
            try:
                self.assertIsNone(resolve_engine_binary("lightpanda"))
            finally:
                if old is None:
                    os.environ.pop("MK_ENGINE_DIR", None)
                else:
                    os.environ["MK_ENGINE_DIR"] = old


def _engine_available(name: str) -> bool:
    return resolve_engine_binary(name) is not None


@unittest.skipUnless(os.environ.get("MK_ENGINE_TESTS", "1") == "1", "engine tests disabled")
class LiveEngineTests(unittest.TestCase):
    """Runs against local fixtures only; skipped when binaries are not installed."""

    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.run_root = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _run_fixture(self, name: str, path: str, marker: str | None = None):
        from core.automation.engines import create_engine

        kwargs = {"run_root": self.run_root / name, "allow_local": True} if name in {"obscura", "moli", "lightpanda"} else {"run_root": self.run_root / name}
        eng = create_engine(name, **kwargs)
        try:
            eng.initialize()
            eng.connect()
            page = eng.new_page()
            eng.navigate(page, self.base + path, timeout=12.0)
            if marker:
                eng.wait_for_ready(page, timeout=4.0, marker=marker)
            else:
                eng.wait_for_ready(page, timeout=3.0)
            data = eng.evaluate_javascript(page, JOB_CARDS_JS)
            card_count = len((data or {}).get("cards") or [])
            shutdown = eng.shutdown()
            return card_count, shutdown
        finally:
            try:
                eng.shutdown()
            except Exception:
                pass

    def test_lightpanda_static_and_dynamic(self):
        if not _engine_available("lightpanda"):
            self.skipTest("lightpanda not installed")
        static_cards, shutdown = self._run_fixture("lightpanda", "/static_board.html")
        self.assertEqual(static_cards, 6)
        self.assertFalse(shutdown.get("process", {}).get("survived", True))
        dynamic_cards, _ = self._run_fixture("lightpanda", "/dynamic_hydrate.html", marker="window.__HYDRATED__")
        self.assertEqual(dynamic_cards, 4)

    def test_obscura_static_and_dynamic(self):
        if not _engine_available("obscura"):
            self.skipTest("obscura not installed")
        static_cards, shutdown = self._run_fixture("obscura", "/static_board.html")
        self.assertEqual(static_cards, 6)
        self.assertFalse(shutdown.get("process", {}).get("survived", True))
        dynamic_cards, _ = self._run_fixture("obscura", "/dynamic_hydrate.html", marker="window.__HYDRATED__")
        self.assertEqual(dynamic_cards, 4)

    def test_moli_static_and_dynamic(self):
        if not _engine_available("moli"):
            self.skipTest("moli not installed")
        static_cards, shutdown = self._run_fixture("moli", "/static_board.html")
        self.assertEqual(static_cards, 6)
        self.assertFalse(shutdown.get("process", {}).get("survived", True))
        dynamic_cards, _ = self._run_fixture("moli", "/dynamic_hydrate.html", marker="window.__HYDRATED__")
        self.assertEqual(dynamic_cards, 4)


if __name__ == "__main__":
    unittest.main()
