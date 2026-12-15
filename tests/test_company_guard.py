"""Company-level dedupe: never apply to the same company twice (core/common/company_guard.py)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.common.company_guard import (
    BLOCK_REASON,
    applied_companies,
    clear_company_cache,
    guard_reason,
    is_company_applied,
    normalize_company,
)


class TestCompanyGuard(unittest.TestCase):
    def setUp(self) -> None:
        clear_company_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.csv = Path(self._tmp.name) / "applications.csv"
        self.csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-15T09:00:00,ats,1,AI Engineer,Acme Inc,u,submitted,,x\n"
            "2026-12-15T09:01:00,indeed,2,ML Engineer,Beta Corp,u,skipped,unanswered_required_question: Q,x\n"
            "2026-12-15T09:02:00,ats,3,Engineer,Gamma LLC,u,failed,captcha_after_submit,x\n"
            "2026-12-15T09:03:00,mygreenhouse,4,Data Scientist,Delta Ltd,u,dry_run,,x\n"
            "2026-12-15T09:04:00,ziprecruiter,5,Platform Eng,Epsilon,u,skipped,unavailable_offsite_ats,x\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        clear_company_cache()
        self._tmp.cleanup()

    def test_normalize_company_variants(self) -> None:
        self.assertEqual(normalize_company("Acme, Inc."), "acme")
        self.assertEqual(normalize_company("ACME LLC"), "acme")
        self.assertEqual(normalize_company("Acme (Remote)"), "acme")
        self.assertEqual(normalize_company("The Acme Corporation"), "acme")
        self.assertEqual(normalize_company("Acme Technologies"), "acme technologies")
        self.assertEqual(normalize_company("  "), "")

    def test_submitted_and_ambiguous_companies_blocked(self) -> None:
        self.assertTrue(is_company_applied("Acme Inc", self.csv))
        self.assertTrue(is_company_applied("ACME LLC", self.csv))
        self.assertTrue(is_company_applied("Gamma", self.csv))  # captcha_after_submit counts

    def test_unsubmitted_companies_not_blocked(self) -> None:
        self.assertFalse(is_company_applied("Beta Corp", self.csv))
        self.assertFalse(is_company_applied("Delta Ltd", self.csv))
        self.assertFalse(is_company_applied("Epsilon", self.csv))
        self.assertFalse(is_company_applied("", self.csv))

    def test_guard_reason_constant(self) -> None:
        self.assertEqual(guard_reason("Acme", self.csv), BLOCK_REASON)
        self.assertEqual(guard_reason("Nobody Inc", self.csv), "")

    def test_cache_refreshes_after_new_submission(self) -> None:
        self.assertFalse(is_company_applied("Delta Ltd", self.csv))
        with self.csv.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-15T10:00:00,ats,9,AI Eng,Delta Ltd,u,submitted,,x\n")
        self.assertTrue(is_company_applied("Delta Ltd", self.csv))

    def test_applied_companies_normalized_set(self) -> None:
        companies = applied_companies(self.csv)
        self.assertEqual(companies, {"acme", "gamma"})

    def test_missing_file_is_empty(self) -> None:
        missing = Path(self._tmp.name) / "nope.csv"
        self.assertFalse(is_company_applied("Acme", missing))
        self.assertEqual(applied_companies(missing), set())


if __name__ == "__main__":
    unittest.main()
