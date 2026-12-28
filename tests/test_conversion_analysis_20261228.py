"""Tests for the historical failure taxonomy and conversion analysis."""

from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core.common import failure_taxonomy as tax
from scripts.ops import conversion_analysis as ca


class TaxonomyTest(unittest.TestCase):
    def test_submitted_is_not_a_loss(self) -> None:
        c = tax.classify_outcome("submitted", "")
        self.assertEqual(c.bucket, tax.SUBMITTED)
        self.assertFalse(tax.is_recoverable(c))

    def test_ambiguous_outcomes_are_never_retryable(self) -> None:
        for status, reason in (
            ("skipped", "modal_incomplete_after_submit"),
            ("skipped", "ashby_unknown_result_after_submit"),
            ("submission_unknown", ""),
            ("needs_review", ""),
            ("failed", "ashby_no_confirmation"),
        ):
            c = tax.classify_outcome(status, reason)
            self.assertEqual(c.bucket, tax.AMBIGUOUS, (status, reason))
            self.assertEqual(c.outcome, tax.OUTCOME_UNKNOWN_SUBMISSION)
            self.assertFalse(tax.is_recoverable(c))

    def test_answer_gaps_are_recoverable(self) -> None:
        c = tax.classify_outcome("skipped", "unanswered_required_question: School*")
        self.assertEqual(c.code, "unanswered_required_question")
        self.assertEqual(c.area, "answer_intelligence")
        self.assertTrue(tax.is_recoverable(c))
        c = tax.classify_outcome("failed", "greenhouse_validation: School*")
        self.assertEqual(c.code, "unanswered_required_question")

    def test_offsite_routing_is_high_recoverability(self) -> None:
        c = tax.classify_outcome("skipped", "unavailable_offsite_ats")
        self.assertEqual(c.bucket, tax.ROUTING_GAP)
        self.assertEqual(c.recoverability, tax.REC_HIGH)

    def test_browser_loss_is_technical_not_ineligibility(self) -> None:
        c = tax.classify_outcome("failed", "Page.goto: Target page, context or browser has been closed")
        self.assertEqual(c.bucket, tax.TECHNICAL)
        self.assertEqual(c.outcome, tax.OUTCOME_TECHNICAL_FAILURE)
        self.assertTrue(tax.is_recoverable(c))

    def test_expired_domain_is_not_recoverable(self) -> None:
        c = tax.classify_outcome("failed", "Page.goto: net::ERR_NAME_NOT_RESOLVED at https://job-boards.example")
        self.assertEqual(c.outcome, tax.OUTCOME_EXPIRED)
        self.assertFalse(tax.is_recoverable(c))

    def test_policy_dedupe_is_not_recoverable(self) -> None:
        for reason in ("company_already_applied", "requisition_already_applied"):
            c = tax.classify_outcome("skipped", reason)
            self.assertEqual(c.bucket, tax.POLICY)
            self.assertFalse(tax.is_recoverable(c))

    def test_platform_cap_is_external(self) -> None:
        c = tax.classify_outcome("failed", "GraphQL errors during CreateJobApplication: Sorry, you've reached the limit")
        self.assertEqual(c.bucket, tax.EXTERNAL)

    def test_normalize_reason_code_groups_numeric_noise(self) -> None:
        self.assertEqual(tax.normalize_reason_code("unanswered_required_question: 1234"), "unanswered_required_question: <n>")
        self.assertEqual(tax.normalize_reason_code(""), "(empty)")

    def test_submission_evidence_helper(self) -> None:
        self.assertTrue(tax.is_submission_evidence("submitted"))
        self.assertTrue(tax.is_submission_evidence("submission_unknown"))
        self.assertFalse(tax.is_submission_evidence("skipped"))

    def test_detect_ats_provider(self) -> None:
        self.assertEqual(ca.detect_ats("https://boards.greenhouse.io/acme/jobs/123"), "greenhouse")
        self.assertEqual(ca.detect_ats("https://jobs.ashbyhq.com/acme/123"), "ashby")
        self.assertEqual(ca.detect_ats("https://jobs.lever.co/acme/123"), "lever")
        self.assertEqual(ca.detect_ats("https://www.ziprecruiter.com/jobs/x"), "aggregator_page")
        self.assertEqual(ca.detect_ats("https://careers.acme.com/apply"), "employer_site")
        self.assertEqual(ca.detect_ats(""), "unknown")


class ConversionAnalysisTest(unittest.TestCase):
    def _write_ledger(self, rows: list[dict[str, str]]) -> Path:
        tmp = Path(tempfile.mkdtemp())
        path = tmp / "applications.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"])
            w.writeheader()
            for r in rows:
                w.writerow({k: r.get(k, "") for k in w.fieldnames})
        return path

    def test_dedupes_rows_into_unique_jobs_and_funnels(self) -> None:
        rows = [
            # same job seen 3 times: skipped -> failed -> submitted
            {"timestamp": "2026-12-01T10:00:00", "platform": "ats", "job_id": "1", "company": "Acme",
             "url": "https://boards.greenhouse.io/acme/jobs/1", "status": "skipped", "reason": "unanswered_required_question: School*"},
            {"timestamp": "2026-12-02T10:00:00", "platform": "ats", "job_id": "1", "company": "Acme",
             "url": "https://boards.greenhouse.io/acme/jobs/1", "status": "failed", "reason": "form_not_ready"},
            {"timestamp": "2026-12-03T10:00:00", "platform": "ats", "job_id": "1", "company": "Acme",
             "url": "https://boards.greenhouse.io/acme/jobs/1", "status": "submitted", "reason": ""},
            # job never attempted, blocked by duplicate company
            {"timestamp": "2026-12-03T11:00:00", "platform": "ziprecruiter", "job_id": "2", "company": "Acme",
             "url": "https://www.ziprecruiter.com/jobs/2", "status": "skipped", "reason": "company_already_applied"},
            # recoverable routing gap
            {"timestamp": "2026-12-03T12:00:00", "platform": "ziprecruiter", "job_id": "3", "company": "Beta",
             "url": "https://www.ziprecruiter.com/jobs/3", "status": "skipped", "reason": "unavailable_offsite_ats"},
            # ambiguous submission
            {"timestamp": "2026-12-03T13:00:00", "platform": "ats", "job_id": "4", "company": "Gamma",
             "url": "https://jobs.ashbyhq.com/gamma/4", "status": "skipped", "reason": "ashby_unknown_result_after_submit"},
        ]
        path = self._write_ledger(rows)
        report = ca.analyze([("MK-0001", path)], top=10)
        self.assertEqual(report["rows_total"], 6)
        self.assertEqual(report["funnel"]["jobs_discovered"], 4)
        self.assertEqual(report["funnel"]["jobs_submitted"], 1)
        self.assertEqual(report["funnel"]["jobs_unknown_submission"], 1)
        self.assertEqual(report["funnel"]["jobs_recoverable"], 1)  # the offsite job
        self.assertEqual(report["companies"]["unique"], 3)
        self.assertEqual(report["companies"]["submitted"], 1)
        codes = {c["code"]: c for c in report["causes"]}
        self.assertEqual(codes["unanswered_required_question"]["rows"], 1)
        self.assertEqual(codes["unavailable_offsite_ats"]["recoverability"], tax.REC_HIGH)
        self.assertIn("greenhouse", report["by_ats"])
        # markdown renders without error and shows the funnel
        md = ca.render_markdown(report)
        self.assertIn("## Funnel", md)
        self.assertIn("unavailable_offsite_ats", md)

    def test_window_filter(self) -> None:
        rows = [
            {"timestamp": "2026-11-01T10:00:00", "platform": "ats", "job_id": "old", "status": "skipped",
             "reason": "unavailable_offsite_ats", "url": "https://x/1"},
            {"timestamp": "2026-12-27T10:00:00", "platform": "ats", "job_id": "new", "status": "skipped",
             "reason": "unavailable_offsite_ats", "url": "https://x/2"},
        ]
        path = self._write_ledger(rows)
        report = ca.analyze([("MK-0001", path)], days=7, now=datetime.fromisoformat("2026-12-28T12:00:00"))
        self.assertEqual(report["rows_total"], 1)
        self.assertEqual(report["funnel"]["jobs_discovered"], 1)

    def test_job_key_falls_back_to_url_without_job_id(self) -> None:
        key1 = ca.job_key({"platform": "ats", "job_id": "", "url": "https://x.com/jobs/5?utm_source=a"})
        key2 = ca.job_key({"platform": "ats", "job_id": "", "url": "https://x.com/jobs/5#apply"})
        self.assertEqual(key1, key2)


if __name__ == "__main__":
    unittest.main()
