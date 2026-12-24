"""Tests for P3 verification-ledger wiring in the shared post-submit lifecycle funnel."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.common import lifecycle
from core.verification import ledger as vledger


class _Loc:
    def __init__(self, text: str, count: int = 0):
        self._text = text
        self._count = count

    @property
    def first(self):
        return self

    def count(self):
        return self._count

    def inner_text(self, timeout=None):
        return self._text


class _Page:
    def __init__(self, url: str, body: str = "", alerts: str = ""):
        self.url = url
        self._body = body
        self._alerts = alerts

    def title(self):
        return "Apply"

    def evaluate(self, js: str):
        return self._body[:2500]

    def wait_for_timeout(self, ms: int):
        return None

    def locator(self, sel: str):
        if sel.strip() == "body":
            return _Loc(self._body, count=1)
        if "alert" in sel:
            return _Loc(self._alerts, count=1 if self._alerts else 0)
        return _Loc("", count=0)


def _env(tmpdir: str, on: bool):
    env = {"MK_VERIFICATION_DIR": tmpdir}
    if on:
        env["MK_VERIFICATION_LEDGER"] = "1"
    return mock.patch.dict(os.environ, env, clear=False)


class VerificationWiringTests(unittest.TestCase):
    def _baseline(self, root, page):
        return lifecycle.capture_submission_baseline(root, page)

    def test_flag_off_writes_nothing_and_returns_same_outcome(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MK_VERIFICATION_DIR": tmp}, clear=False):
                os.environ.pop("MK_VERIFICATION_LEDGER", None)
                root = _Page("https://jobs.example/apply", body="Submit your application")
                page = _Page("https://jobs.example/apply", body="Submit your application")
                baseline = self._baseline(root, page)
                self.assertEqual(baseline.attempt_id, "")
                after = _Page("https://jobs.example/apply/confirmation", body="Thank you for applying!")
                status, reason = lifecycle.verify_post_submit_outcome(root, after, baseline, platform="greenhouse",
                                                                      poll_attempts=1, poll_interval_ms=0)
            self.assertEqual(status, "submitted")
            self.assertEqual(reason, "greenhouse_submitted")
            self.assertFalse((Path(tmp) / "intents.jsonl").exists())
            self.assertFalse((Path(tmp) / "outcomes.jsonl").exists())

    def test_flag_on_records_intent_before_and_confirmed_after(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _env(tmp, True):
                root = _Page("https://jobs.example/apply", body="Submit your application")
                page = _Page("https://jobs.example/apply", body="Submit your application")
                baseline = self._baseline(root, page)
                self.assertTrue(baseline.attempt_id, "intent must be recorded before submit")
                intents, _ = vledger.read_ledger(tmp)
                self.assertEqual(len(intents), 1)
                self.assertEqual(intents[0]["attempt_id"], baseline.attempt_id)
                self.assertEqual(intents[0]["url"], "https://jobs.example/apply")

                after = _Page("https://jobs.example/apply/confirmation", body="Thank you for applying!")
                status, reason = lifecycle.verify_post_submit_outcome(root, after, baseline, platform="greenhouse",
                                                                      poll_attempts=1, poll_interval_ms=0)
                self.assertEqual((status, reason), ("submitted", "greenhouse_submitted"))
                self.assertEqual(vledger.latest_state(tmp, baseline.attempt_id), vledger.CONFIRMED)
                self.assertEqual(vledger.pending_reconciliation(tmp), [])

    def test_submission_unknown_without_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _env(tmp, True):
                root = _Page("https://jobs.example/apply", body="Submit your application")
                baseline = self._baseline(root, root)
                after = _Page("https://jobs.example/apply", body="Submit your application")
                status, _reason = lifecycle.verify_post_submit_outcome(root, after, baseline, platform="lever",
                                                                      poll_attempts=1, poll_interval_ms=0)
                self.assertEqual(status, "submission_unknown")
                self.assertEqual(vledger.latest_state(tmp, baseline.attempt_id), vledger.SUBMISSION_UNKNOWN)
                pending = vledger.pending_reconciliation(tmp)
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0]["attempt_id"], baseline.attempt_id)

    def test_validation_failure_records_retryable_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _env(tmp, True):
                root = _Page("https://jobs.example/apply", body="Submit your application")
                baseline = self._baseline(root, root)
                after = _Page("https://jobs.example/apply", body="Submit your application",
                              alerts="Please fix the required fields")
                status, _reason = lifecycle.verify_post_submit_outcome(root, after, baseline, platform="ashby",
                                                                      poll_attempts=1, poll_interval_ms=0)
                self.assertEqual(status, "failed")
                state = vledger.latest_state(tmp, baseline.attempt_id)
                self.assertEqual(state, vledger.VALIDATION_FAILED)
                self.assertTrue(vledger.retry_allowed(state))

    def test_ledger_failure_never_breaks_submission_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _env(tmp, True), mock.patch.object(vledger, "record_intent", side_effect=OSError("disk full")):
                root = _Page("https://jobs.example/apply", body="x")
                baseline = self._baseline(root, root)
                self.assertEqual(baseline.attempt_id, "")
            out = {}
            with tempfile.TemporaryDirectory() as tmp2:
                with _env(tmp2, True):
                    root = _Page("https://jobs.example/apply", body="x")
                    baseline = self._baseline(root, root)
                    self.assertTrue(baseline.attempt_id)
                    with mock.patch.object(vledger, "record_outcome", side_effect=RuntimeError("boom")):
                        after = _Page("https://jobs.example/apply/confirmation", body="Thank you for applying!")
                        status, reason = lifecycle.verify_post_submit_outcome(root, after, baseline, platform="greenhouse",
                                                                              poll_attempts=1, poll_interval_ms=0)
                    out = {"status": status, "reason": reason}
            self.assertEqual(out["status"], "submitted")

    def test_evidence_written_is_fresh_and_bound_to_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _env(tmp, True):
                root = _Page("https://jobs.example/apply", body="x")
                baseline = self._baseline(root, root)
                after = _Page("https://jobs.example/apply/confirmation", body="Thank you for applying!")
                lifecycle.verify_post_submit_outcome(root, after, baseline, platform="greenhouse",
                                                     poll_attempts=1, poll_interval_ms=0)
                _intents, outcomes = vledger.read_ledger(tmp)
                self.assertEqual(len(outcomes), 1)
                row = outcomes[0]
                self.assertEqual(row["attempt_id"], baseline.attempt_id)
                self.assertEqual(row["state"], vledger.CONFIRMED)
                kinds = [a["kind"] for a in row.get("accepted", [])]
                self.assertIn("confirmation_page", kinds)
                self.assertEqual(row.get("rejected"), [])


if __name__ == "__main__":
    unittest.main()
