"""Quota opt-out: daily_limit / weekly_limit == 0 means unlimited (owner setting)."""

import os
import tempfile
import unittest
from contextlib import chdir
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.candidates import CandidateRegistry, run_scheduler_tick
from core.candidates.scheduler import effective_limits, evaluate_schedule_eligibility


def _csv(n: int, ts: str) -> str:
    return "timestamp,status\n" + "".join(f"{ts},submitted\n" for _ in range(n))


class EffectiveLimitsTests(unittest.TestCase):
    def test_zero_means_unlimited(self):
        self.assertEqual(effective_limits({"daily_limit": 0, "weekly_limit": 0}, {}), (0, 0))
        self.assertEqual(effective_limits({"daily_limit": "unlimited"}, {}), (0, 0))

    def test_missing_keeps_historical_defaults(self):
        self.assertEqual(effective_limits({}, {}), (25, 125))
        self.assertEqual(effective_limits({"daily_limit": 30}, {}), (30, 150))


class UnlimitedEligibilityTests(unittest.TestCase):
    def _setup(self, root: Path, daily, weekly):
        reg = CandidateRegistry(data_dir=root / "data", repo_root=root)
        reg.create_candidate(candidate_id="MK-0001", is_owner=True, full_name="Synthetic",
                             email="x@example.com", live_apply_allowed=True, daily_limit=daily)
        ctx = reg.get_context("MK-0001")
        # 53 submissions this week — the amount that previously hit the weekly cap.
        ctx.csv_path.write_text(_csv(53, "2026-12-18T10:00:00+00:00"))
        reg.upsert_schedule("MK-0001", enabled=True, timezone_name="UTC", mode="dry_run",
                            start_hour=0, end_hour=23, daily_limit=daily, weekly_limit=weekly,
                            allowed_platforms=["ats"])
        return reg, ctx

    def test_zero_limits_stay_eligible_past_old_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg, ctx = self._setup(Path(tmp), 0, 0)
            cand = reg.get_candidate("MK-0001")
            sched = reg.get_schedule("MK-0001")
            ok, reason = evaluate_schedule_eligibility(
                cand, sched, ctx, repo_root=reg.repo_root,
                now_utc=datetime(2026, 12, 18, 12, tzinfo=timezone.utc))
            self.assertTrue(ok, reason)
            self.assertEqual(reason, "eligible")

    def test_positive_limit_still_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg, ctx = self._setup(Path(tmp), 30, 100)
            cand = reg.get_candidate("MK-0001")
            sched = reg.get_schedule("MK-0001")
            ok, reason = evaluate_schedule_eligibility(
                cand, sched, ctx, repo_root=reg.repo_root,
                now_utc=datetime(2026, 12, 18, 12, tzinfo=timezone.utc))
            self.assertFalse(ok)
            self.assertTrue(("daily_limit_reached_" in reason) or reason.startswith("weekly_limit_reached_"), reason)

    def test_tick_runs_full_limit_when_unlimited(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg, _ = self._setup(Path(tmp), 0, 0)
            with patch("core.candidates.scheduler.subprocess.run",
                       return_value=SimpleNamespace(returncode=0)) as run:
                run_scheduler_tick(reg, now_utc=datetime(2026, 12, 18, 12, tzinfo=timezone.utc),
                                   limit_per_candidate=5)
            cmd = run.call_args.args[0]
            self.assertEqual(int(cmd[cmd.index("--limit") + 1]), 5)


class ThrottleUnlimitedTests(unittest.TestCase):
    def test_max_per_day_zero_is_unlimited(self):
        from core.common.throttle import Throttle

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "applications.csv"
            ledger.write_text(_csv(7, datetime.now().astimezone().isoformat(timespec="seconds")))
            with chdir(root), patch.dict(os.environ, {"MK_PAUSE": "0"}):
                unlimited = Throttle(min_delay_sec=0, max_per_day=0, csv_path=str(ledger),
                                     stop_file=str(root / "STOP"), pause_file=str(root / "PAUSE"))
                self.assertTrue(unlimited.can_apply())
                capped = Throttle(min_delay_sec=0, max_per_day=7, csv_path=str(ledger),
                                  stop_file=str(root / "STOP"), pause_file=str(root / "PAUSE"))
                self.assertFalse(capped.can_apply())


if __name__ == "__main__":
    unittest.main()
