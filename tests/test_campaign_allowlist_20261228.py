"""Tests for the explicit campaign allowlist (MK-0001 exclusion)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core.candidates import CandidateRegistry, run_scheduler_tick
from core.candidates.allowlist import is_candidate_allowed, load_allowlist

REPO = Path(__file__).resolve().parents[1]


class AllowlistHelperTests(unittest.TestCase):
    def test_missing_file_means_unrestricted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(load_allowlist(tmp))
            self.assertTrue(is_candidate_allowed(tmp, "MK-0001"))

    def test_file_restricts_and_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "campaign_allowlist.json").write_text(json.dumps({"allowed": ["MK-0002", "MK-0003"]}))
            self.assertEqual(load_allowlist(tmp), {"MK-0002", "MK-0003"})
            self.assertFalse(is_candidate_allowed(tmp, "MK-0001"))
            os.environ["MK_CAMPAIGN_ALLOWLIST"] = "MK-0004"
            try:
                self.assertEqual(load_allowlist(tmp), {"MK-0004"})
            finally:
                os.environ.pop("MK_CAMPAIGN_ALLOWLIST", None)

    def test_corrupt_file_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "campaign_allowlist.json").write_text("{not json")
            self.assertEqual(load_allowlist(tmp), set())
            self.assertFalse(is_candidate_allowed(tmp, "MK-0002"))


class AllowlistSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.reg = CandidateRegistry(data_dir=root / "data", repo_root=root)
        for cid in ("MK-0002", "MK-0003", "MK-9001"):
            self.reg.create_candidate(candidate_id=cid, full_name=f"Candidate {cid}", email=f"{cid.lower()}@example.com",
                                      profile={"fullName": f"Candidate {cid}", "email": f"{cid.lower()}@example.com"},
                                      authorization={"status": "approved", "liveApplyAllowed": False}, daily_limit=3)
            self.reg.upsert_schedule(cid, enabled=True, mode="dry_run", daily_limit=3, timezone_name="UTC",
                                     allowed_platforms=["ats"], start_hour=0, end_hour=23,
                                     working_days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])

    def _executed(self, results):
        return sorted(r["candidate_id"] for r in results if r.get("executed"))

    def test_without_allowlist_every_candidate_is_eligible(self) -> None:
        res = run_scheduler_tick(self.reg, executor=lambda ctx, sched: 0)
        self.assertEqual(self._executed(res), ["MK-0002", "MK-0003", "MK-9001"])

    def test_allowlist_excludes_owner_and_other_candidates(self) -> None:
        (self.reg.data_dir / "campaign_allowlist.json").write_text(json.dumps({"allowed": ["MK-0002", "MK-0003"]}))
        res = run_scheduler_tick(self.reg, executor=lambda ctx, sched: 0)
        self.assertEqual(self._executed(res), ["MK-0002", "MK-0003"])
        blocked = {r["candidate_id"]: r["reason"] for r in res if not r.get("executed")}
        self.assertEqual(blocked, {"MK-9001": "not_in_campaign_allowlist"})

    def test_owner_is_never_scheduled_when_allowlist_has_only_non_owners(self) -> None:
        (self.reg.data_dir / "campaign_allowlist.json").write_text(json.dumps({"allowed": ["MK-0002", "MK-0003", "MK-0004", "MK-0005"]}))
        res = run_scheduler_tick(self.reg, executor=lambda ctx, sched: 0)
        self.assertNotIn("MK-9001", self._executed(res))
        self.assertTrue(all(r.get("reason") == "not_in_campaign_allowlist" for r in res if not r.get("executed")))


class RunPyAllowlistGuardTests(unittest.TestCase):
    def test_run_py_refuses_excluded_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
            reg.create_candidate(candidate_id="MK-0003", full_name="Excluded Candidate", email="x@example.com",
                                 profile={"fullName": "Excluded Candidate", "email": "x@example.com"},
                                 authorization={"status": "approved", "liveApplyAllowed": True})
            (data_dir / "campaign_allowlist.json").write_text(json.dumps({"allowed": ["MK-0002"]}))
            proc = subprocess.run(
                [sys.executable, str(REPO / "scripts" / "run.py"), "--candidate", "MK-0003",
                 "--data-dir", str(data_dir), "--platform", "ats"],
                capture_output=True, text=True, timeout=120, cwd=str(root),
            )
            self.assertEqual(proc.returncode, 3, proc.stdout[-300:] + proc.stderr[-300:])
            self.assertIn("[campaign-allowlist] MK-0003", proc.stdout)


if __name__ == "__main__":
    unittest.main()

class RunPyOwnerExclusionTests(unittest.TestCase):
    def test_owner_legacy_candidate_is_refused_when_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "campaign_allowlist.json").write_text(json.dumps({"allowed": ["MK-0002", "MK-0003", "MK-0004", "MK-0005"], "excluded": ["MK-0001"]}))
            proc = subprocess.run(
                [sys.executable, str(REPO / "scripts" / "run.py"), "--candidate", "MK-0001",
                 "--data-dir", str(data_dir), "--platform", "ats"],
                capture_output=True, text=True, timeout=120, cwd=str(root),
            )
            self.assertEqual(proc.returncode, 3, proc.stdout[-300:] + proc.stderr[-300:])
            self.assertIn("[campaign-allowlist] MK-0001", proc.stdout)


if __name__ == "__main__":
    unittest.main()
