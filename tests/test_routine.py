"""Daily routine (scripts/ops/routine.py) helpers: plan, running-process parse, ledger counts."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("routine", ROOT / "scripts" / "ops" / "routine.py")
routine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routine)


class TestRoutineHelpers(unittest.TestCase):
    def test_submitted_counts_only_counts_confirmed_today(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "applications.csv"
            csv_path.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-15T09:00:00,ats,1,A,C,u,submitted,,x\n"
                "2026-12-15T09:01:00,ats,2,B,C,u,skipped,expired_posting,x\n"
                "2026-12-15T09:02:00,indeed,3,C,C,u,submitted,,x\n"
                "2026-12-14T09:03:00,indeed,4,D,C,u,submitted,,x\n",
                encoding="utf-8",
            )
            counts = routine.submitted_counts(csv_path, "2026-12-15")
            self.assertEqual(counts, {"ats": 1, "indeed": 1})

    def test_parse_running_platforms(self) -> None:
        ps = (
            "mkazi 1 -u scripts/ops/supervise.py --platform ats --target 100 --never-skip\n"
            "mkazi 2 -u scripts/run.py --platform ziprecruiter --send --target-sent 80\n"
            "mkazi 3 -u scripts/ops/supervise.py --platform indeed --target 50\n"
            "mkazi 4 grep supervise.py --platform dice\n"
            "mkazi 5 /usr/bin/python something_else.py\n"
        )
        self.assertEqual(routine.parse_running_platforms(ps), {"ats", "ziprecruiter", "indeed"})

    def test_plan_actions_top_up_running_done(self) -> None:
        plan = routine.plan_actions(
            counts={"ats": 60, "ziprecruiter": 100, "mygreenhouse": 2},
            running={"ats"},
            platforms=["ats", "ziprecruiter", "mygreenhouse", "dice"],
            target=100,
        )
        self.assertEqual(
            plan,
            [
                ("ats", "running", 40),
                ("ziprecruiter", "done", 0),
                ("mygreenhouse", "top_up", 98),
                ("dice", "top_up", 100),
            ],
        )

    def test_remaining_never_negative_when_over_target(self) -> None:
        plan = routine.plan_actions({"ats": 130}, set(), ["ats"], 100)
        self.assertEqual(plan, [("ats", "done", 0)])

    def test_profile_checkable_splits_ats_out(self) -> None:
        checkable, others = routine.profile_checkable(["ats", "wellfound", "dice", "builtin"])
        self.assertEqual(checkable, ["wellfound", "dice", "builtin"])
        self.assertEqual(others, ["ats"])

    def test_partition_uses_recorded_status_and_checks_only_new(self) -> None:
        recorded = {
            "wellfound": {"status": "ready"},
            "dice": {"status": "needs_login", "notes": ["dice session is signed out"]},
        }
        ready, to_verify, blocked = routine.partition_candidates(
            ["wellfound", "dice", "linkedin"], recorded
        )
        self.assertEqual(ready, ["wellfound"])
        self.assertEqual(to_verify, ["linkedin"])  # never checked -> treated as new
        self.assertEqual(blocked, {"dice": "needs_login (dice session is signed out)"})

    def test_partition_recheck_forces_verify(self) -> None:
        recorded = {"wellfound": {"status": "ready"}, "dice": {"status": "needs_login"}}
        ready, to_verify, blocked = routine.partition_candidates(
            ["wellfound", "dice"], recorded, recheck=True
        )
        self.assertEqual(ready, [])
        self.assertEqual(to_verify, ["wellfound", "dice"])
        self.assertEqual(blocked, {})

    def test_verify_profiles_reports_error_when_profile_setup_fails(self) -> None:
        # An unknown-platform rejection must surface an error note, never a silent 'unknown'.
        results = routine.verify_profiles(["notarealplatform"], send=False)
        self.assertEqual(results["notarealplatform"]["status"], "error")
        self.assertIn("profile_setup failed", results["notarealplatform"]["notes"][0])


if __name__ == "__main__":
    unittest.main()
