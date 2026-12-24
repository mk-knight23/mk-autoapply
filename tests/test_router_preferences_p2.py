"""P2 tests: per-domain engine preferences, performance-history ordering, resource history."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.automation import browser_config as bc
from core.automation import engine_metrics
from core.automation.capabilities import TASK_DISCOVER
from core.automation.registry import EngineRegistry
from core.automation.router import AutomationRouter
from core.orchestration import resources


def _probes(names):
    return {n: (lambda: (True, "ok")) for n in names}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {
            "MK_BROWSER_CONFIG": str(self.root / "engine_config.json"),
            "MK_TAB_STATE_ROOT": str(self.root),
            "MK_ENGINE_METRICS": str(self.root / "logs" / "browser" / "engine_metrics.jsonl"),
            "MK_ENGINE_QUALIFICATION": str(self.root / "qualification.json"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in ("MK_BROWSER_MODE", "MK_RESOURCE_HISTORY"):
            os.environ.pop(key, None)
        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(json.dumps({
            "lightpanda": {"status": "promoted", "scope": "discovery_only"},
            "obscura": {"status": "promoted", "scope": "discovery_only"},
            "moli": {"status": "promoted", "scope": "discovery_only"},
        }), encoding="utf-8")

    def router(self, cfg=None):
        cfg = cfg or bc.load_browser_config(self.root)
        names = ["official_ats", "httpx", "scrapling", "lightpanda", "obscura", "moli",
                 "playwright_native", "playwright_cdp", "firecrawl", "human_review"]
        engines = EngineRegistry(probes=_probes(names), browser_config=cfg, config_root=self.root)
        return AutomationRouter(engines=engines, browser_config=cfg, config_root=self.root)


class DomainPreferenceTests(_Base):
    def test_domain_preference_reorders_for_matching_host(self):
        cfg = bc.set_domain_preference("greenhouse.io", ["moli"], self.root)
        router = self.router(cfg)
        d = router.route(TASK_DISCOVER, {"url": "https://boards.greenhouse.io/acme"})
        self.assertEqual(d.engine, "moli")
        # non-matching host keeps the default order
        d2 = router.route(TASK_DISCOVER, {"url": "https://jobs.lever.co/acme"})
        self.assertEqual(d2.engine, "official_ats")

    def test_domain_preference_suffix_and_longest_match(self):
        bc.set_domain_preference("greenhouse.io", ["moli"], self.root)
        cfg = bc.set_domain_preference("boards.greenhouse.io", ["obscura"], self.root)
        self.assertEqual(bc.domain_preference_for("boards.greenhouse.io", cfg), ["obscura"])
        self.assertEqual(bc.domain_preference_for("job-boards.greenhouse.io", cfg), ["moli"])
        self.assertEqual(bc.domain_preference_for("example.com", cfg), [])

    def test_invalid_domain_rejected(self):
        with self.assertRaises(ValueError):
            bc.set_domain_preference("https://x/y", ["lightpanda"], self.root)

    def test_domain_preference_never_overrides_mode(self):
        bc.set_mode("chrome_only", self.root)
        cfg = bc.load_browser_config(self.root)
        cfg = bc.clone_config(cfg)
        cfg["domain_preferences"] = {"greenhouse.io": ["lightpanda"]}
        router = self.router(cfg)
        d = router.route(TASK_DISCOVER, {"url": "https://boards.greenhouse.io/acme"})
        self.assertNotEqual(d.engine, "lightpanda")  # mode gate still wins
        self.assertEqual(d.engine, "official_ats")


class PerformanceHistoryOrderTests(_Base):
    def _record(self, engine, *, ok, ms, n=1):
        for _ in range(n):
            engine_metrics.record_task(engine, "discovery", ok=ok, ms=ms, root=self.root)

    def test_history_reorders_lightweight_tier_by_success_then_latency(self):
        # moli succeeds faster than lightpanda, obscura fails -> moli, lightpanda, obscura
        self._record("moli", ok=True, ms=800, n=3)
        self._record("lightpanda", ok=True, ms=2000, n=3)
        self._record("obscura", ok=False, ms=300, n=3)
        router = self.router()
        prio = router._priority(TASK_DISCOVER, {})
        light = [e for e in prio if e in {"lightpanda", "obscura", "moli"}]
        self.assertEqual(light, ["moli", "lightpanda", "obscura"])
        # default tier ordering still puts browserless engines first
        self.assertEqual(prio[:3], ("official_ats", "httpx", "scrapling"))

    def test_history_does_not_reorder_without_measurements(self):
        router = self.router()
        prio = router._priority(TASK_DISCOVER, {})
        self.assertEqual([e for e in prio if e in {"lightpanda", "obscura", "moli"}],
                         ["lightpanda", "obscura", "moli"])

    def test_history_can_be_disabled(self):
        self._record("moli", ok=True, ms=500, n=3)
        cfg = bc.load_browser_config(self.root)
        cfg = bc.clone_config(cfg)
        cfg["use_performance_history"] = False
        router = self.router(cfg)
        prio = router._priority(TASK_DISCOVER, {})
        self.assertEqual([e for e in prio if e in {"lightpanda", "obscura", "moli"}],
                         ["lightpanda", "obscura", "moli"])

    def test_history_never_bypasses_qualification(self):
        self._record("moli", ok=True, ms=500, n=3)
        # demote moli: it must not be routed even though it is the fastest
        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(json.dumps({
            "lightpanda": {"status": "promoted", "scope": "discovery_only"},
        }), encoding="utf-8")
        router = self.router()
        d = router.route(TASK_DISCOVER, {"browser_allowed": True})
        self.assertNotEqual(d.engine, "moli")


class ResourceHistoryTests(_Base):
    def _snapshot(self, **kw):
        base = dict(timestamp=1700000000.0, total_memory_mb=16384.0, available_memory_mb=6000.0,
                    available_memory_pct=36.6, load_1m=2.0, cpu_count=8, load_per_core=0.25,
                    automation_rss_mb=420.5, automation_processes=3, source="test")
        base.update(kw)
        return resources.ResourceSnapshot(**base)

    def test_append_writes_measured_row_and_rotates(self):
        path = resources.resource_history_path(self.root)
        resources.append_resource_history(self._snapshot(), "green", root=self.root, max_lines=3)
        for i in range(4):
            resources.append_resource_history(self._snapshot(automation_rss_mb=100.0 + i), "yellow" if i == 3 else "green",
                                              root=self.root, max_lines=3)
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 3)
        rows = [json.loads(line) for line in lines]
        self.assertEqual(rows[-1]["automation_rss_mb"], 103.0)
        self.assertEqual(rows[-1]["state"], "yellow")
        self.assertAlmostEqual(rows[-1]["avail_pct"], 36.6, places=1)

    def test_governor_sample_writes_history(self):
        gov = resources.ResourceGovernor()
        os.environ["MK_RESOURCE_HISTORY"] = "1"
        gov.sample(collector=lambda: self._snapshot(), force=True)
        path = resources.resource_history_path(self.root)
        self.assertTrue(path.is_file())
        row = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])
        self.assertEqual(row["state"], gov.state)
        self.assertIn("automation_rss_mb", row)

    def test_history_can_be_disabled_and_never_raises(self):
        os.environ["MK_RESOURCE_HISTORY"] = "0"
        resources.append_resource_history(self._snapshot(), "green", root=self.root)
        self.assertFalse(resources.resource_history_path(self.root).exists())
        del os.environ["MK_RESOURCE_HISTORY"]
        with mock.patch.object(resources, "resource_history_path", side_effect=RuntimeError("boom")):
            resources.append_resource_history(self._snapshot(), "green", root=self.root)  # swallowed

    def test_dashboard_reads_history_rows(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "browser_intel_data", Path(__file__).resolve().parents[1] / "scripts" / "web" / "browser_intel_data.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        resources.append_resource_history(self._snapshot(), "green", root=self.root)
        resources.append_resource_history(self._snapshot(automation_rss_mb=450.0), "yellow", root=self.root)
        out = mod.build_resource_history(self.root)
        self.assertTrue(out["available"])
        self.assertEqual(len(out["rows"]), 2)
        self.assertEqual(out["rows"][-1]["automation_rss_mb"], 450.0)


class FormPreparationScopeTests(_Base):
    def test_webkit_form_preparation_routes_prepare_but_never_submission(self):
        from core.automation.capabilities import TASK_PREPARE, TASK_SUBMIT

        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(json.dumps({
            "webkit": {"status": "promoted", "scope": "form_preparation"},
        }), encoding="utf-8")
        cfg = bc.load_browser_config(self.root)
        priority_probes = ["webkit", "playwright_chromium", "selenium", "agent_browser",
                           "browser_skill", "human_review", "official_ats", "httpx", "scrapling",
                           "lightpanda", "obscura", "moli", "firecrawl"]
        engines = EngineRegistry(probes=_probes(priority_probes), browser_config=cfg, config_root=self.root)
        router = AutomationRouter(engines=engines, browser_config=cfg, config_root=self.root)
        d = router.route(TASK_PREPARE, {"candidate_id": "MK-0001"})
        self.assertEqual(d.engine, "webkit")
        self.assertEqual(d.workflow, "application_preparation")
        d_submit = router.route(TASK_SUBMIT, {"candidate_id": "MK-0001", "live_submission_allowed": True})
        self.assertNotEqual(d_submit.engine, "webkit")
        # form inspection is covered by form_preparation scope
        d_form = router.route(TASK_PREPARE, {"candidate_id": "MK-0001", "workflow": "form_inspection"})
        self.assertEqual(d_form.engine, "webkit")

    def test_discovery_only_engine_cannot_be_routed_for_form_inspection(self):
        from core.automation.capabilities import TASK_PREPARE

        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(json.dumps({
            "lightpanda": {"status": "promoted", "scope": "discovery_only"},
        }), encoding="utf-8")
        cfg = bc.load_browser_config(self.root)
        engines = EngineRegistry(probes=_probes(["lightpanda", "human_review"]), browser_config=cfg,
                                 config_root=self.root)
        router = AutomationRouter(engines=engines, browser_config=cfg, config_root=self.root)
        d = router.route(TASK_PREPARE, {"workflow": "form_inspection"})
        self.assertNotEqual(d.engine, "lightpanda")


if __name__ == "__main__":
    unittest.main()
