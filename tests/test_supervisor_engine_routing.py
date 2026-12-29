"""Tests for the opt-in supervisor ↔ engine router gate (core/orchestration/engine_routing.py)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.orchestration import engine_routing as er


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {
            "MK_BROWSER_CONFIG": str(self.root / "engine_config.json"),
            "MK_TAB_STATE_ROOT": str(self.root),
            "MK_ENGINE_QUALIFICATION": str(self.root / "qualification.json"),
            "MK_ENGINE_METRICS": str(self.root / "logs" / "browser" / "engine_metrics.jsonl"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in ("MK_SUPERVISOR_ENGINE_ROUTING", "MK_SUPERVISOR_ROUTING_ADVISORY"):
            os.environ.pop(key, None)
        er.reset_dedupe()
        self.addCleanup(er.reset_dedupe)


class DefaultOffTests(_Base):
    def test_flags_off_is_a_noop(self):
        allowed, info = er.worker_gate(self.root, worker_kind="discovery", platform="greenhouse", worker_id="w1")
        self.assertTrue(allowed)
        self.assertEqual(info, {})
        self.assertFalse(er.routing_log_path(self.root).exists())

    def test_flags_parse(self):
        self.assertFalse(er.routing_enabled())
        with mock.patch.dict(os.environ, {"MK_SUPERVISOR_ENGINE_ROUTING": "1"}):
            self.assertTrue(er.routing_enabled())
        with mock.patch.dict(os.environ, {"MK_SUPERVISOR_ROUTING_ADVISORY": "true"}):
            self.assertTrue(er.advisory_enabled())


class DecisionTests(_Base):
    def test_discovery_decision_uses_browserless_engine(self):
        info = er.route_for_worker(self.root, worker_kind="discovery", platform="greenhouse", worker_id="w1")
        self.assertEqual(info["workflow"], "discovery")
        self.assertTrue(info["allowed"])
        self.assertIn(info["engine"], {"official_ats", "httpx", "scrapling", "lightpanda", "obscura", "moli",
                                       "playwright_native", "playwright_cdp", "human_review"})
        self.assertEqual(info["worker_id"], "w1")
        self.assertTrue(info["mode"])

    def test_advisory_records_deduplicated_decision(self):
        os.environ["MK_SUPERVISOR_ROUTING_ADVISORY"] = "1"
        for _ in range(3):
            allowed, info = er.worker_gate(self.root, worker_kind="discovery", platform="greenhouse", worker_id="w1")
            self.assertTrue(allowed)
            self.assertTrue(info)
        path = er.routing_log_path(self.root)
        self.assertTrue(path.is_file())
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)  # identical decisions are deduplicated

    def test_enforcement_blocks_when_no_compatible_engine(self):
        from core.automation.router import RouteDecision

        os.environ["MK_SUPERVISOR_ENGINE_ROUTING"] = "1"
        blocked = RouteDecision(task_kind="application_preparation", engine="human_review",
                                reason="NO_COMPATIBLE_ENGINE: missing_capability=application_preparation",
                                mode="chromium_free", workflow="application_preparation",
                                missing_capability="application_preparation",
                                recommended_action="switch mode")
        with mock.patch("core.automation.router.AutomationRouter.route", return_value=blocked):
            allowed, info = er.worker_gate(self.root, worker_kind="application", platform="indeed", worker_id="a1")
        self.assertFalse(allowed)
        self.assertEqual(info["missing_capability"], "application_preparation")
        self.assertIn("switch mode", info["recommended_action"])
        lines = [json.loads(line) for line in er.routing_log_path(self.root).read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines[-1]["allowed"], False)

    def test_enforcement_allows_when_router_finds_engine(self):
        os.environ["MK_SUPERVISOR_ENGINE_ROUTING"] = "1"
        allowed, info = er.worker_gate(self.root, worker_kind="discovery", platform="greenhouse", worker_id="w1")
        self.assertTrue(allowed)
        self.assertNotEqual(info["engine"], "human_review")


class SupervisorGateTests(_Base):
    def _supervisor(self):
        from core.orchestration.config import ExecutionConfig
        from core.orchestration.supervisor import Supervisor
        from core.orchestration.workers import WorkerSpec

        spec = WorkerSpec(id="indeed-discovery", label="Indeed Discovery", kind="discovery",
                          platform="indeed", argv=("python", "-c", "pass"), uses_browser=True)
        cfg = ExecutionConfig()
        cfg.resource_guard = False
        cfg.discovery_concurrency = 1
        sup = Supervisor(self.root, execution=cfg, workers=[spec], allow_existing=True,
                         printer=lambda *_: None)
        return sup

    def test_default_off_supervisor_starts_discovery_worker(self):
        sup = self._supervisor()
        started: list[str] = []
        with mock.patch.object(sup, "_start_worker", side_effect=lambda h: started.append(h.spec.id)):
            sup._start_non_apply()
        self.assertEqual(started, ["indeed-discovery"])

    def test_enforcement_flag_blocks_worker_when_router_has_no_engine(self):
        from core.automation.router import RouteDecision

        os.environ["MK_SUPERVISOR_ENGINE_ROUTING"] = "1"
        sup = self._supervisor()
        blocked = RouteDecision(task_kind="discover", engine="human_review",
                                reason="NO_COMPATIBLE_ENGINE: missing_capability=public_discovery",
                                mode="chrome_only", workflow="discovery",
                                missing_capability="public_discovery", recommended_action="switch mode")
        started: list[str] = []
        with mock.patch("core.automation.router.AutomationRouter.route", return_value=blocked), \
                mock.patch.object(sup, "_start_worker", side_effect=lambda h: started.append(h.spec.id)):
            sup._start_non_apply()
        self.assertEqual(started, [])
        self.assertTrue(er.routing_log_path(self.root).is_file())


if __name__ == "__main__":
    unittest.main()
