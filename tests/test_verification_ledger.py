"""Tests for evidence-backed submission verification."""

from __future__ import annotations

import tempfile
import time
import unittest

from core.verification.ledger import (
    CONFIRMED,
    FAILED_BEFORE_SUBMIT,
    MANUAL_REVIEW,
    RECONCILIATION_REQUIRED,
    SUBMISSION_UNKNOWN,
    VALIDATION_FAILED,
    Evidence,
    SubmissionIntent,
    classify_outcome,
    latest_state,
    pending_reconciliation,
    record_intent,
    record_outcome,
    retry_allowed,
    validate_evidence,
)


class VerificationTests(unittest.TestCase):
    def _intent(self) -> SubmissionIntent:
        return SubmissionIntent(
            candidate_id="MK-0003",
            job_id="job-42",
            employer_id="elastic",
            resume_version="v3",
            answer_version="a7",
            worker_id="ats-greenhouse-1",
            browser_identity="cdp:9224",
            url="https://boards.greenhouse.io/elastic/jobs/42",
            platform="ats",
            at=time.time(),
        )

    def test_pre_submit_states_are_retryable(self):
        intent = self._intent()
        d1 = classify_outcome(intent, [], validation_failed=True)
        self.assertEqual(d1.state, VALIDATION_FAILED)
        self.assertTrue(retry_allowed(d1.state))
        d2 = classify_outcome(intent, [], pre_submit_error="navigation_timeout")
        self.assertEqual(d2.state, FAILED_BEFORE_SUBMIT)
        self.assertTrue(retry_allowed(d2.state))

    def test_confirmed_requires_fresh_matching_strong_evidence(self):
        intent = self._intent()
        fresh = Evidence(kind="confirmation_page", captured_at=time.time() + 1, text="Thank you for applying",
                         candidate_id="MK-0003", job_id="job-42")
        d = classify_outcome(intent, [fresh])
        self.assertEqual(d.state, CONFIRMED)
        self.assertFalse(retry_allowed(d.state))

    def test_stale_and_mismatched_evidence_rejected(self):
        intent = self._intent()
        stale = Evidence(kind="confirmation_page", captured_at=intent.at - 600, text="Thank you for applying",
                         candidate_id="MK-0003", job_id="job-42")
        other_candidate = Evidence(kind="confirmation_page", captured_at=time.time() + 1, candidate_id="MK-0001", job_id="job-42")
        other_job = Evidence(kind="application_id", captured_at=time.time() + 1, application_id="999", candidate_id="MK-0003", job_id="job-0")
        wrong_attempt = Evidence(kind="app_id", captured_at=time.time() + 1, attempt_id="zzz")
        d = classify_outcome(intent, [stale, other_candidate, other_job, wrong_attempt])
        self.assertEqual(d.state, SUBMISSION_UNKNOWN)
        self.assertEqual(len(d.rejected), 4)
        whys = {r["why"] for r in d.rejected}
        self.assertIn("stale_evidence_before_intent", whys)
        self.assertIn("candidate_mismatch", whys)
        self.assertIn("job_mismatch", whys)

    def test_screenshot_alone_never_confirms(self):
        intent = self._intent()
        shot = Evidence(kind="screenshot", captured_at=time.time() + 1, screenshot_path="logs/evidence/x.png",
                        candidate_id="MK-0003", job_id="job-42")
        d = classify_outcome(intent, [shot])
        self.assertNotEqual(d.state, CONFIRMED)
        self.assertEqual(d.state, SUBMISSION_UNKNOWN)
        d2 = classify_outcome(intent, [shot], reconciliation_attempted=True)
        self.assertEqual(d2.state, RECONCILIATION_REQUIRED)

    def test_rejection_and_manual_review(self):
        intent = self._intent()
        d = classify_outcome(intent, [], explicit_rejection=True)
        self.assertEqual(d.state, MANUAL_REVIEW)
        fresh = Evidence(kind="application_id", captured_at=time.time() + 1, application_id="A1",
                         candidate_id="MK-0003", job_id="job-42")
        d2 = classify_outcome(intent, [fresh], explicit_rejection=True)
        self.assertEqual(d2.state, MANUAL_REVIEW)
        self.assertIn("confirmation", d2.reason)

    def test_validate_evidence_rules(self):
        intent = self._intent()
        ok, why = validate_evidence(intent, Evidence(kind="email_receipt", captured_at=time.time() + 1, candidate_id="MK-0003"))
        self.assertTrue(ok, why)
        bad, why = validate_evidence(intent, Evidence(kind="carrier_pigeon", captured_at=time.time() + 1))
        self.assertFalse(bad)
        self.assertEqual(why, "unknown_evidence_kind")
        no_time, why = validate_evidence(intent, Evidence(kind="confirmation_page", captured_at=0))
        self.assertFalse(no_time)

    def test_ledger_append_and_pending_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            confirmed = self._intent()
            unknown = self._intent()
            failed = self._intent()
            record_intent(tmp, confirmed)
            record_intent(tmp, unknown)
            record_intent(tmp, failed)
            record_outcome(tmp, classify_outcome(confirmed, [Evidence(kind="application_id", captured_at=time.time() + 1, application_id="X1", candidate_id="MK-0003", job_id="job-42")]))
            record_outcome(tmp, classify_outcome(unknown, []))
            record_outcome(tmp, classify_outcome(failed, [], validation_failed=True))
            self.assertEqual(latest_state(tmp, confirmed.attempt_id), CONFIRMED)
            self.assertEqual(latest_state(tmp, unknown.attempt_id), SUBMISSION_UNKNOWN)
            pending = pending_reconciliation(tmp)
            self.assertEqual([p["attempt_id"] for p in pending], [unknown.attempt_id])
            self.assertEqual(pending[0]["state"], SUBMISSION_UNKNOWN)
            # outcomes are append-only: a later reconciliation updates the latest state
            record_outcome(tmp, classify_outcome(unknown, [], reconciliation_attempted=True))
            self.assertEqual(latest_state(tmp, unknown.attempt_id), RECONCILIATION_REQUIRED)
            self.assertEqual(pending_reconciliation(tmp)[0]["state"], RECONCILIATION_REQUIRED)


if __name__ == "__main__":
    unittest.main()
