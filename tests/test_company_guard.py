"""Requisition-level dedupe (core/common/company_guard.py).

Policy since 2026-12-17: multiple distinct roles at one company are fine; the same
requisition (platform id / canonical URL / ATS id / company+title) is never applied twice.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from core.common.company_guard import (
    BLOCK_REASON,
    IN_PROGRESS_REASON,
    applied_companies,
    canonical_url,
    claim_company,
    claim_for_application,
    clear_company_cache,
    find_requisition_match,
    guard_reason,
    is_requisition_applied,
    normalize_company,
    normalize_title,
    release_company,
    requisition_tokens,
)


class TestRequisitionGuard(unittest.TestCase):
    def setUp(self) -> None:
        clear_company_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.csv = Path(self._tmp.name) / "applications.csv"
        self.csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-15T09:00:00,ats,1,AI Engineer,Acme Inc,https://boards.greenhouse.io/acme/jobs/12345?gh_src=xyz,submitted,,x\n"
            "2026-12-15T09:01:00,indeed,2,ML Engineer,Beta Corp,https://www.indeed.com/viewjob?jk=abc,skipped,unanswered_required_question: Q,x\n"
            "2026-12-15T09:02:00,ats,3,Engineer,Gamma LLC,https://jobs.lever.co/gamma/11111111-2222-3333-4444-555555555555,failed,captcha_after_submit,x\n"
            "2026-12-15T09:03:00,mygreenhouse,4,Data Scientist,Delta Ltd,https://my.greenhouse.io/jobs/44,dry_run,,x\n"
            "2026-12-15T09:04:00,ziprecruiter,5,Platform Eng,Epsilon,https://www.ziprecruiter.com/jobs/eps,skipped,unavailable_offsite_ats,x\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        clear_company_cache()
        self._tmp.cleanup()

    # ------------------------------------------------------------ normalisation

    def test_normalize_company_variants(self) -> None:
        self.assertEqual(normalize_company("Acme, Inc."), "acme")
        self.assertEqual(normalize_company("ACME LLC"), "acme")
        self.assertEqual(normalize_company("Acme (Remote)"), "acme")
        self.assertEqual(normalize_company("The Acme Corporation"), "acme")
        self.assertEqual(normalize_company("Acme Technologies"), "acmetechnologies")
        self.assertEqual(normalize_company("Scale AI"), normalize_company("Scaleai"))
        self.assertEqual(normalize_company("SCALE-AI, Inc."), "scaleai")
        self.assertEqual(normalize_company("Talkdesk2"), "talkdesk")
        self.assertEqual(normalize_company("  "), "")

    def test_normalize_title(self) -> None:
        self.assertEqual(normalize_title("AI Engineer (Remote)"), "ai engineer")
        self.assertEqual(normalize_title("Senior AI Engineer - Remote"), "senior ai engineer")
        self.assertNotEqual(normalize_title("AI Engineer"), normalize_title("Senior AI Engineer"))
        self.assertEqual(normalize_title("Full-Stack AI Developer [US]"), "full stack ai developer")

    def test_canonical_url(self) -> None:
        self.assertEqual(
            canonical_url("https://www.Boards.Greenhouse.io/acme/jobs/12345/?utm_source=x&gh_src=y"),
            "boards.greenhouse.io/acme/jobs/12345?gh_src=y",
        )
        self.assertEqual(canonical_url(""), "")

    def test_requisition_tokens(self) -> None:
        self.assertIn("req:98765", requisition_tokens("https://boards.greenhouse.io/x/jobs?gh_jid=98765"))
        self.assertIn(
            "uuid:11111111-2222-3333-4444-555555555555",
            requisition_tokens("https://jobs.lever.co/gamma/11111111-2222-3333-4444-555555555555"),
        )
        self.assertIn("job:boards.greenhouse.io:12345", requisition_tokens("https://boards.greenhouse.io/acme/jobs/12345"))

    # -------------------------------------------------------- ledger duplicates

    def test_company_with_one_application_does_not_block_other_roles(self) -> None:
        self.assertEqual(
            guard_reason(
                "Acme Inc", self.csv, title="Staff Data Engineer",
                url="https://boards.greenhouse.io/acme/jobs/99999",
            ),
            "",
        )
        self.assertFalse(
            is_requisition_applied(
                "Acme Inc", self.csv, title="Staff Data Engineer",
                url="https://boards.greenhouse.io/acme/jobs/99999",
            )
        )

    def test_blanket_guard_without_identity_never_blocks(self) -> None:
        self.assertEqual(guard_reason("Acme", self.csv), "")
        self.assertEqual(guard_reason("Gamma", self.csv), "")

    def test_same_requisition_blocks(self) -> None:
        self.assertEqual(guard_reason("Acme", self.csv, title="AI Engineer"), BLOCK_REASON)
        # normalised title ignores the "(Remote)" suffix
        self.assertEqual(guard_reason("Acme", self.csv, title="AI Engineer (Remote)"), BLOCK_REASON)
        # same ATS requisition id under a different company spelling
        self.assertEqual(
            guard_reason("ACME LLC", self.csv, url="https://boards.greenhouse.io/acme/jobs?gh_jid=12345"),
            BLOCK_REASON,
        )
        # same canonical URL with tracking noise
        self.assertEqual(
            guard_reason("Acme", self.csv, url="https://boards.greenhouse.io/acme/jobs/12345?utm_source=z"),
            BLOCK_REASON,
        )

    def test_ambiguous_submit_counts_as_applied(self) -> None:
        self.assertTrue(
            is_requisition_applied(
                "Gamma", self.csv,
                url="https://jobs.lever.co/gamma/11111111-2222-3333-4444-555555555555",
            )
        )

    def test_non_applied_rows_do_not_block(self) -> None:
        self.assertFalse(is_requisition_applied("Beta Corp", self.csv, title="ML Engineer"))
        self.assertFalse(is_requisition_applied("Delta Ltd", self.csv, title="Data Scientist"))
        self.assertFalse(is_requisition_applied("Epsilon", self.csv, title="Platform Eng"))

    def test_cache_refreshes_after_new_submission(self) -> None:
        self.assertFalse(is_requisition_applied("Delta Ltd", self.csv, title="Data Scientist"))
        with self.csv.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-15T10:00:00,ats,9,Data Scientist,Delta Ltd,https://my.greenhouse.io/jobs/44,submitted,,x\n")
        self.assertTrue(is_requisition_applied("Delta Ltd", self.csv, title="Data Scientist"))

    def test_find_requisition_match_by_platform_job_id(self) -> None:
        row = find_requisition_match("Acme", self.csv, job_id="1", platform="ats")
        self.assertIsNotNone(row)
        self.assertEqual(row["job_id"], "1")
        self.assertIsNone(find_requisition_match("Acme", self.csv, job_id="1", platform="indeed"))

    def test_applied_companies_reporting(self) -> None:
        self.assertEqual(applied_companies(self.csv), {"acme", "gamma"})

    def test_missing_file_is_empty(self) -> None:
        missing = Path(self._tmp.name) / "nope.csv"
        self.assertFalse(is_requisition_applied("Acme", missing, title="AI Engineer"))
        self.assertEqual(applied_companies(missing), set())

    # ----------------------------------------------------------------- claims

    def test_claims_are_per_requisition_not_per_company(self) -> None:
        self.assertTrue(claim_company("NewCo", self.csv, owner="ats", title="AI Engineer"))
        # same role (same title) → same claim key → re-entrant for same pid
        self.assertTrue(claim_company("NewCo", self.csv, owner="ats", title="AI Engineer"))
        # a different role at the same company → distinct claim file
        self.assertTrue(claim_company("NewCo", self.csv, owner="ats", title="Data Engineer"))
        claims_dir = Path(self._tmp.name) / "logs" / "company_claims"
        files = sorted(p.name for p in claims_dir.glob("newco__*.json"))
        self.assertEqual(len(files), 2)
        # another live process holding the same requisition blocks us
        first = claims_dir / files[0]
        for attempt_title in ("AI Engineer", "Data Engineer"):
            holder = claims_dir / next(
                p.name for p in claims_dir.glob("newco__*.json")
                if json.loads(p.read_text(encoding="utf-8")).get("title") == normalize_title(attempt_title)
            )
            info = json.loads(holder.read_text(encoding="utf-8"))
            info["pid"] = os.getppid()
            holder.write_text(json.dumps(info), encoding="utf-8")
            self.assertFalse(claim_company("NewCo", self.csv, owner="ats", title=attempt_title))
        # ...but a brand-new role is still claimable
        self.assertTrue(claim_company("NewCo", self.csv, owner="ats", title="Product Engineer"))

    def test_claim_for_application_blocks_only_matching_requisition(self) -> None:
        self.assertEqual(claim_for_application("Acme", self.csv, title="AI Engineer"), BLOCK_REASON)
        self.assertEqual(claim_for_application("Acme", self.csv, title="Staff Prompt Engineer"), "")
        self.assertEqual(claim_for_application("FreshCo", self.csv, title="AI Engineer"), "")

    def test_in_progress_reason(self) -> None:
        self.assertTrue(claim_company("BusyCo", self.csv, owner="ats", title="AI Engineer"))
        claim_file = next((Path(self._tmp.name) / "logs" / "company_claims").glob("busyco__*.json"))
        info = json.loads(claim_file.read_text(encoding="utf-8"))
        info["pid"] = os.getppid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        self.assertEqual(
            claim_for_application("BusyCo", self.csv, title="AI Engineer"), IN_PROGRESS_REASON
        )

    def test_release_frees_own_claim_only(self) -> None:
        self.assertTrue(claim_company("RelCo", self.csv, owner="ats", title="AI Engineer"))
        claim_file = next((Path(self._tmp.name) / "logs" / "company_claims").glob("relco__*.json"))
        info = json.loads(claim_file.read_text(encoding="utf-8"))
        info["pid"] = os.getppid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        release_company("RelCo", self.csv, title="AI Engineer")
        self.assertTrue(claim_file.exists())
        info["pid"] = os.getpid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        release_company("RelCo", self.csv, title="AI Engineer")
        self.assertFalse(claim_file.exists())

    def test_dead_pid_claim_is_reclaimed(self) -> None:
        self.assertTrue(claim_company("DeadCo", self.csv, owner="ats", title="AI Engineer"))
        path = next((Path(self._tmp.name) / "logs" / "company_claims").glob("deadco__*.json"))
        proc = subprocess.Popen(["/usr/bin/true"])
        proc.wait()
        info = json.loads(path.read_text(encoding="utf-8"))
        info["pid"] = proc.pid
        path.write_text(json.dumps(info), encoding="utf-8")
        self.assertTrue(claim_company("DeadCo", self.csv, owner="ats", title="AI Engineer"))


if __name__ == "__main__":
    unittest.main()
