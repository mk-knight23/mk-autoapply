"""Tests for the adaptive resource governor (stdlib only, no real browser needed)."""

from __future__ import annotations

import unittest

from core.orchestration.config import ExecutionConfig
from core.orchestration.resources import (
    ResourceGovernor,
    ResourceSnapshot,
    ResourceThresholds,
    _parse_ps_rss,
    _parse_vm_stat,
    classify,
    collect_snapshot,
)


def snap(pct=80.0, rss=500.0, load=0.5, cpus=4):
    return ResourceSnapshot(
        timestamp=1.0,
        total_memory_mb=16384.0,
        available_memory_mb=16384.0 * pct / 100.0,
        available_memory_pct=pct,
        load_1m=load,
        cpu_count=cpus,
        load_per_core=load / cpus,
        automation_rss_mb=rss,
        automation_processes=3,
        source="test",
    )


class ResourceGovernorTests(unittest.TestCase):
    def test_classify_green_yellow_orange_red(self):
        th = ResourceThresholds()
        self.assertEqual(classify(snap(pct=80, rss=1000, load=1), th), "green")
        self.assertEqual(classify(snap(pct=15, rss=1000, load=1), th), "yellow")
        self.assertEqual(classify(snap(pct=8, rss=1000, load=1), th), "orange")
        self.assertEqual(classify(snap(pct=3, rss=1000, load=1), th), "red")
        self.assertEqual(classify(snap(pct=80, rss=7000, load=1), th), "orange")
        self.assertEqual(classify(snap(pct=80, rss=8500, load=1), th), "red")
        self.assertEqual(classify(snap(pct=80, rss=4900, load=1), th), "yellow")

    def test_hysteresis_recovery_requires_stable_samples(self):
        g = ResourceGovernor(thresholds=ResourceThresholds(recovery_stable_samples=3))
        self.assertEqual(g.sample(lambda: snap(pct=80), force=True), "green")
        self.assertEqual(g.sample(lambda: snap(pct=3), force=True), "red")
        # One healthy sample moves only to recovery, not immediately green.
        self.assertEqual(g.sample(lambda: snap(pct=80), force=True), "recovery")
        self.assertEqual(g.sample(lambda: snap(pct=80), force=True), "recovery")
        self.assertEqual(g.sample(lambda: snap(pct=80), force=True), "green")
        # Another red quickly re-enters red without delay.
        self.assertEqual(g.sample(lambda: snap(pct=2), force=True), "red")

    def test_admission_and_capacity_limits(self):
        g = ResourceGovernor()
        g.state = "green"
        self.assertTrue(g.allows_new_apply())
        self.assertEqual(g.apply_limit(3), 3)
        self.assertEqual(g.discovery_limit(4), 4)

        g.state = "yellow"
        self.assertTrue(g.allows_new_apply())
        self.assertEqual(g.apply_limit(3), 2)
        self.assertEqual(g.discovery_limit(4), 3)

        g.state = "orange"
        self.assertFalse(g.allows_new_apply())
        self.assertFalse(g.allows_new_discovery())
        self.assertEqual(g.apply_limit(3), 0)
        self.assertEqual(g.discovery_limit(4), 0)

        g.state = "red"
        self.assertFalse(g.allows_new_apply())
        self.assertEqual(g.apply_limit(3), 0)

        g.state = "recovery"
        self.assertTrue(g.allows_new_apply())
        self.assertEqual(g.apply_limit(3), 2)
        self.assertEqual(g.discovery_limit(4), 3)

    def test_snapshot_to_dict_has_expected_keys(self):
        data = snap().to_dict()
        for key in ("available_memory_pct", "load_per_core", "automation_rss_mb", "source"):
            self.assertIn(key, data)

    def test_vm_stat_parser(self):
        text = (
            "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free:                               1000.\n"
            "Pages inactive:                           2000.\n"
            "Pages speculative:                         500.\n"
            "Pages purgeable:                           100.\n"
            "Pages wired down:                         3000.\n"
        )
        page_size, pages = _parse_vm_stat(text)
        self.assertEqual(page_size, 16384)
        self.assertEqual(pages, 3600)

    def test_ps_rss_parser_counts_only_automation(self):
        text = (
            "  1024 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/Users/x/.mk-autoapply-live/user_data\n"
            " 20480 /usr/bin/python3 scripts/run.py --platform ats\n"
            "  4096 /Applications/Safari\n"
        )
        mb, count = _parse_ps_rss(text)
        self.assertAlmostEqual(mb, (1024 + 20480) / 1024.0, places=2)
        # count includes only the two automation commands
        self.assertEqual(count, 2)

    def test_config_fields_and_clamping(self):
        cfg = ExecutionConfig.from_config({
            "execution": {
                "resource_guard": True,
                "resource_poll_interval_sec": 1,
                "automation_memory_soft_limit_mb": 300,
                "automation_memory_hard_limit_mb": 100,
                "resource_recovery_stable_samples": 0,
            }
        })
        self.assertTrue(cfg.resource_guard)
        self.assertEqual(cfg.resource_poll_interval_sec, 5)
        self.assertEqual(cfg.automation_memory_soft_limit_mb, 500)
        self.assertGreaterEqual(cfg.automation_memory_hard_limit_mb, 1000)
        self.assertEqual(cfg.resource_recovery_stable_samples, 1)
        d = cfg.to_dict()
        self.assertIn("resource_guard", d)

    def test_collect_snapshot_returns_bounded_percentages(self):
        s = collect_snapshot(ps_output=" 1024 /usr/bin/python3 scripts/run.py --platform ats\n")
        self.assertGreaterEqual(s.available_memory_pct, 0.0)
        self.assertLessEqual(s.available_memory_pct, 100.0)
        self.assertGreaterEqual(s.automation_processes, 1)


    def test_supervisor_admission_gated_by_resource_state(self):
        import tempfile
        from pathlib import Path
        from core.orchestration.supervisor import Supervisor
        from core.orchestration.workers import APPLY_KIND, DISCOVERY_KIND, WorkerSpec

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [
                WorkerSpec(id="apply-1", label="apply", kind=APPLY_KIND, platform="ats", argv=("true",), uses_browser=True),
                WorkerSpec(id="disc-1", label="disc", kind=DISCOVERY_KIND, platform="ats", argv=("true",), uses_browser=True),
            ]
            sup = Supervisor(
                root, workers=workers,
                execution=ExecutionConfig(application_tab_concurrency=2, discovery_concurrency=2, resource_guard=True),
                state_dir=root / "state",
            )
            started = []
            sup._start_worker = lambda handle: (started.append(handle.spec.id), setattr(handle, "state", "running"))

            sup.resources.state = "orange"
            sup._start_apply()
            sup._start_non_apply()
            self.assertEqual(started, [])

            sup.resources.state = "red"
            sup._start_apply()
            self.assertEqual(started, [])

            sup.resources.state = "green"
            sup._start_apply()
            self.assertEqual(started, ["apply-1"])


if __name__ == "__main__":
    unittest.main()
