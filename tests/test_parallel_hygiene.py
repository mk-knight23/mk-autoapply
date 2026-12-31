"""Tests for P4 parallelism: engine capacity limits, governor capacity wiring, engine hygiene."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.automation.engines.base import EngineCapability
from core.automation.engines.process_manager import (
    BrowserProcessManager,
    ManagedProcess,
    resolve_engine_binary,
)
from core.discovery.providers.base import DiscoveryRequest
from core.discovery.providers.lightweight_browser import LightweightBrowserProvider
from core.discovery.routine_step import governor_capacity
from core.orchestration.engine_hygiene import cleanup_engines, inspect_engines
from core.orchestration.resources import ResourceGovernor


class EngineCapacityLimitTests(unittest.TestCase):
    def test_engine_limit_by_state(self):
        g = ResourceGovernor()
        g.state = "green"
        self.assertEqual(g.engine_limit(4), 4)
        self.assertEqual(g.engine_limit(0), 0)
        g.state = "yellow"
        self.assertEqual(g.engine_limit(4), 3)
        self.assertEqual(g.engine_limit(1), 1)
        g.state = "orange"
        self.assertEqual(g.engine_limit(4), 2)
        self.assertEqual(g.engine_limit(2), 1)
        self.assertEqual(g.engine_limit(1), 0)
        g.state = "red"
        self.assertEqual(g.engine_limit(4), 0)
        g.state = "recovery"
        self.assertEqual(g.engine_limit(4), 2)
        self.assertEqual(g.engine_limit(1), 1)


class _StubEngine:
    capability = EngineCapability(engine="lightpanda", version="1.0.10", supports_javascript=True)

    def initialize(self): return None
    def connect(self): return None
    def new_page(self): return object()
    def navigate(self, page, url, timeout=15.0): return None
    def wait_for_ready(self, page, *, timeout=5.0, marker=None): return True

    def evaluate_javascript(self, page, expr):
        return {"title": "t", "cards": [{"job_id": "J1", "title": "AI Engineer", "location": "Remote", "url": "/j1"}],
                "closed": False, "vacancy_status": ""}

    def get_resource_usage(self): return {"rss_mb": 30.0}
    def shutdown(self): return {"shutdown_sec": 0.05, "process": {"graceful": True, "survived": False}}


class ProviderCapacityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("core.discovery.providers.lightweight_browser.resolve_engine_binary",
                                     return_value="/fixture/lightpanda"))

    def _provider(self, capacity, max_concurrent=2):
        created = []

        def factory(name):
            created.append(name)
            return _StubEngine()

        prov = LightweightBrowserProvider(engine_name="lightpanda",
                                          qualification_fn=lambda n: (True, "promoted"),
                                          engine_factory=factory, admission=lambda: True,
                                          max_concurrent=max_concurrent, capacity=capacity)
        return prov, created

    def test_zero_capacity_blocks_engine_launch(self):
        prov, created = self._provider(capacity=lambda base: 0)
        self.assertEqual(prov.effective_cap(), 0)
        res = prov.discover(DiscoveryRequest(kind="browser_listing", url="https://careers.example.com/jobs"))
        self.assertEqual(res.jobs, [])
        self.assertEqual(res.errors, ["discovery_throttled:engine_capacity"])
        self.assertEqual(created, [])
        self.assertEqual(prov.active_count(), 0)

    def test_capacity_shrinks_and_recovers(self):
        state = {"cap": 2}
        prov, _ = self._provider(capacity=lambda base: min(base, state["cap"]), max_concurrent=4)
        self.assertEqual(prov.effective_cap(), 2)
        ok1, _ = prov._try_acquire(prov.effective_cap())
        ok2, _ = prov._try_acquire(prov.effective_cap())
        ok3, why3 = prov._try_acquire(prov.effective_cap())
        self.assertTrue(ok1 and ok2)
        self.assertFalse(ok3)
        self.assertEqual(why3, "max_concurrent_reached")
        prov._release()
        prov._release()
        state["cap"] = 4
        self.assertEqual(prov.effective_cap(), 4)

    def test_capacity_error_falls_back_to_static_cap(self):
        def boom(base):
            raise RuntimeError("governor down")

        prov, _ = self._provider(capacity=boom, max_concurrent=3)
        self.assertEqual(prov.effective_cap(), 3)


class GovernorCapacityWiringTests(unittest.TestCase):
    def test_governor_capacity_maps_engine_limit(self):
        from unittest.mock import patch

        g = ResourceGovernor()
        cap = governor_capacity(g)
        self.assertIsNotNone(cap)
        with patch.object(g, "sample", return_value=None):
            g.state = "green"
            self.assertEqual(cap(4), 4)
            g.state = "yellow"
            self.assertEqual(cap(4), 3)
            g.state = "orange"
            self.assertEqual(cap(4), 2)
            g.state = "red"
            self.assertEqual(cap(4), 0)
            g.state = "recovery"
            self.assertEqual(cap(4), 2)

    def test_governor_capacity_none_for_legacy_governor(self):
        class Legacy:
            def sample(self, *a, **k):
                return "green"

            def allows_new_discovery(self):
                return True

        self.assertIsNone(governor_capacity(Legacy()))
        self.assertIsNone(governor_capacity(None))

    def test_governor_capacity_error_falls_back_to_base(self):
        class Bad:
            def sample(self, *a, **k):
                return "green"

            def engine_limit(self, base):
                raise RuntimeError("boom")

        self.assertEqual(governor_capacity(Bad())(4), 4)


class _StubManager:
    def __init__(self, procs, orphans=None):
        self._procs = procs
        self._orphans = orphans or []
        self.shutdown_pids: list[int] = []

    def list_processes(self, prune_dead: bool = True):
        return list(self._procs)

    def find_orphans(self, engine_root=None):
        return list(self._orphans)

    def health(self, proc):
        return {"alive": True, "cdp_ready": True, "rss_mb": 33.0, "cpu_seconds": 0.1}

    def shutdown(self, proc, grace: float = 4.0):
        self.shutdown_pids.append(int(proc.pid))
        return {"pid": int(proc.pid), "name": proc.name, "graceful": True, "killed": False, "survived": False}


class EngineHygieneTests(unittest.TestCase):
    def _proc(self, age_sec: float):
        # use a live pid (this process) so _pid_alive succeeds
        return ManagedProcess(name="lightpanda", pid=os.getpid(), port=9300, exe="/x/lightpanda",
                              started_at=time.time() - age_sec, start_token="")

    def test_inspect_marks_old_managed_engine_eligible(self):
        now = time.time()
        mgr = _StubManager([self._proc(3600)], orphans=[{"pid": 222, "cmdline": "/x/engines/lightpanda serve"}])
        rep = inspect_engines(manager=mgr, idle_timeout_min=10, now=now)
        self.assertEqual(rep["managed_count"], 1)
        self.assertEqual(rep["eligible_pids"], [os.getpid()])
        self.assertTrue(rep["managed"][0]["eligible_for_shutdown"])
        self.assertEqual(rep["orphan_count"], 1)
        rep2 = inspect_engines(manager=mgr, idle_timeout_min=120, now=now)
        self.assertEqual(rep2["eligible_pids"], [])

    def test_cleanup_dry_run_does_not_shutdown(self):
        mgr = _StubManager([self._proc(3600)])
        rep = cleanup_engines(apply=False, idle_timeout_min=10, manager=mgr)
        self.assertTrue(rep["dry_run"])
        self.assertEqual(rep["shutdown"], [])
        self.assertEqual(mgr.shutdown_pids, [])

    def test_cleanup_apply_shuts_down_only_eligible(self):
        import subprocess

        old = self._proc(3600)
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            fresh = ManagedProcess(name="moli", pid=sleeper.pid, port=9301, exe="/x/moli",
                                   started_at=time.time() - 5, start_token="")
            mgr = _StubManager([old, fresh])
            rep = cleanup_engines(apply=True, idle_timeout_min=10, manager=mgr)
            self.assertEqual(mgr.shutdown_pids, [os.getpid()])
            self.assertEqual(len(rep["shutdown"]), 1)
            self.assertFalse(rep.get("dry_run", False))
        finally:
            sleeper.kill()
            sleeper.wait(timeout=5)

    def test_maintenance_tick_includes_engine_hygiene(self):
        from scripts.ops.maintenance_tick import run_maintenance

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("core.orchestration.engine_hygiene.cleanup_engines",
                            return_value={"managed": [], "managed_count": 0, "eligible_pids": [],
                                          "orphans": [], "orphan_count": 0, "shutdown": []}) as ce:
                rep = run_maintenance(root=Path(tmp), apply=False, engine_hygiene=True, engine_idle_min=15.0)
            ce.assert_called_once_with(apply=False, idle_timeout_min=15.0)
            self.assertIn("engines", rep)
            self.assertEqual(rep["engines"]["managed_count"], 0)


@unittest.skipUnless(resolve_engine_binary("lightpanda") is not None, "lightpanda not installed")
class LiveEngineHygieneTests(unittest.TestCase):
    def test_real_engine_shutdown_by_hygiene(self):
        from core.automation.engines import create_engine
        import psutil

        with tempfile.TemporaryDirectory() as tmp:
            run_root = Path(tmp)
            manager = BrowserProcessManager(root=run_root)
            engine = create_engine("lightpanda", manager=manager, run_root=run_root,
                                   profile_dir=run_root / "profile", log_path=run_root / "engine.log")
            try:
                engine.initialize()
                pid = engine.managed.pid
                rep = inspect_engines(manager=manager, idle_timeout_min=0)
                self.assertEqual(rep["managed_count"], 1)
                self.assertIn(pid, rep["eligible_pids"])
                cleaned = cleanup_engines(apply=True, idle_timeout_min=0, manager=manager)
                self.assertEqual(len(cleaned["shutdown"]), 1)
                self.assertFalse(cleaned["shutdown"][0]["survived"])
                # Reap the Popen handle (zombie until waited) and confirm the process is gone.
                if engine._proc is not None:
                    try:
                        engine._proc.wait(timeout=2.0)
                    except Exception:
                        pass
                self.assertFalse(psutil.pid_exists(pid))
                self.assertEqual(manager.list_processes(), [])
            finally:
                try:
                    engine.shutdown()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()
