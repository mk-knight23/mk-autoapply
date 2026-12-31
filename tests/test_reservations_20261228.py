"""Durable application reservation tests (SQLite lifecycle, races, integration)."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core.platforms.ats import overflow
from core.verification import reservations as rv


class _TempStoreMixin:
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "logs" / "application_reservations.sqlite3"
        self.store = rv.ReservationStore(self.db)
        self._env = dict(os.environ)
        os.environ["MK_APPLICATION_RESERVATIONS"] = "1"
        os.environ["MK_RESERVATIONS_DB"] = str(self.db)
        os.environ["MK_INTERVENTION_ROOT"] = str(self.tmp / "interventions")
        os.environ["MK_HUMAN_INTERVENTION_ENABLED"] = "0"

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)


class LifecycleTest(_TempStoreMixin, unittest.TestCase):
    def test_claim_then_duplicate_claim_is_held(self) -> None:
        ok, reason, row = self.store.claim("MK-0001", "ats:1", worker_id="w1")
        self.assertTrue(ok)
        self.assertEqual(reason, "claimed")
        self.assertEqual(row["state"], rv.RESERVED)
        ok2, reason2, _ = self.store.claim("MK-0001", "ats:1", worker_id="w2")
        self.assertFalse(ok2)
        self.assertEqual(reason2, "held")

    def test_other_candidate_is_isolated(self) -> None:
        self.assertTrue(self.store.claim("MK-0001", "ats:1")[0])
        ok, reason, _ = self.store.claim("MK-0003", "ats:1")
        self.assertTrue(ok)
        self.assertEqual(reason, "claimed")

    def test_full_lifecycle_to_verified_submitted_blocks_forever(self) -> None:
        self.store.claim("MK-0001", "ats:2")
        self.store.transition("MK-0001", "ats:2", rv.FORM_OPENED)
        self.store.transition("MK-0001", "ats:2", rv.FORM_COMPLETED)
        self.store.transition("MK-0001", "ats:2", rv.READY_TO_SUBMIT)
        self.store.transition("MK-0001", "ats:2", rv.SUBMISSION_INITIATED)
        row = self.store.transition("MK-0001", "ats:2", rv.VERIFIED_SUBMITTED, evidence="confirmation_page")
        self.assertEqual(row["state"], rv.VERIFIED_SUBMITTED)
        self.assertEqual(row["evidence"], "confirmation_page")
        ok, reason, _ = self.store.claim("MK-0001", "ats:2")
        self.assertFalse(ok)
        self.assertEqual(reason, "already_submitted")
        with self.assertRaises(rv.ReservationError):
            self.store.transition("MK-0001", "ats:2", rv.RESERVED)

    def test_unknown_submission_cannot_be_reclaimed_or_blindly_retried(self) -> None:
        self.store.claim("MK-0001", "ats:3")
        self.store.transition("MK-0001", "ats:3", rv.SUBMISSION_INITIATED)
        self.store.transition("MK-0001", "ats:3", rv.UNKNOWN_PENDING_REVIEW)
        ok, reason, _ = self.store.claim("MK-0001", "ats:3")
        self.assertFalse(ok)
        self.assertEqual(reason, "already_submitted")
        with self.assertRaises(rv.ReservationError):
            self.store.transition("MK-0001", "ats:3", rv.RESERVED)
        # reconcile with evidence that it never landed → retryable again
        row = self.store.reconcile("MK-0001", "ats:3", submitted=False, evidence="no employer record")
        self.assertEqual(row["state"], rv.FAILED_RECOVERABLE)
        self.assertTrue(self.store.claim("MK-0001", "ats:3", worker_id="w2")[0])

    def test_expired_lease_is_takeover_eligible(self) -> None:
        self.store.claim("MK-0001", "ats:4", worker_id="w1", lease_sec=1)
        ok, reason, _ = self.store.claim("MK-0001", "ats:4", worker_id="w2", lease_sec=60)
        self.assertFalse(ok)  # still inside the 1 s lease
        # simulate expiry without sleeping
        row = self.store.get("MK-0001", "ats:4")
        self.assertIsNotNone(row)
        self.store._connect().execute(
            "UPDATE application_reservations SET lease_expires_at = ? WHERE candidate_id = ? AND job_key = ?",
            (0.0, "MK-0001", "ats:4"),
        ).connection.commit()
        ok2, reason2, row2 = self.store.claim("MK-0001", "ats:4", worker_id="w2", lease_sec=60)
        self.assertTrue(ok2)
        self.assertEqual(reason2, "claimed_takeover")
        self.assertEqual(row2["worker_id"], "w2")

    def test_pre_submit_failure_releases_for_retry(self) -> None:
        self.store.claim("MK-0001", "ats:5")
        self.store.release("MK-0001", "ats:5", reason="form_not_ready")
        ok, reason, _ = self.store.claim("MK-0001", "ats:5", worker_id="w2")
        self.assertTrue(ok)

    def test_illegal_transition_raises(self) -> None:
        self.store.claim("MK-0001", "ats:6")
        with self.assertRaises(rv.ReservationError):
            self.store.transition("MK-0001", "ats:6", rv.DISCOVERED)  # never move backwards
        with self.assertRaises(rv.ReservationError):
            self.store.transition("MK-0001", "ats:6", "NOT_A_STATE")

    def test_events_are_recorded(self) -> None:
        self.store.claim("MK-0001", "ats:7", worker_id="w1")
        self.store.transition("MK-0001", "ats:7", rv.FAILED_RECOVERABLE, reason="form_not_ready")
        events = self.store.events("MK-0001", "ats:7")
        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[0]["state"], rv.FAILED_RECOVERABLE)

    def test_counts(self) -> None:
        self.store.claim("MK-0001", "a")
        self.store.claim("MK-0001", "b")
        self.store.claim("MK-0001", "b")
        self.assertEqual(self.store.counts().get(rv.RESERVED), 2)

    def test_concurrent_claims_have_one_winner(self) -> None:
        results: list[bool] = []
        lock = threading.Lock()

        def worker(name: str) -> None:
            store = rv.ReservationStore(self.db)
            ok, _reason, _row = store.claim("MK-0001", "ats:race", worker_id=name)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for r in results if r), 1, results)


class DisabledByDefaultTest(unittest.TestCase):
    def test_claim_for_run_is_disabled_without_env(self) -> None:
        env = dict(os.environ)
        try:
            os.environ.pop("MK_APPLICATION_RESERVATIONS", None)
            os.environ.pop("MK_RESERVATIONS_DB", None)
            ok, reason = rv.claim_for_run(candidate_id="MK-0001", job_key="ats:x")
            self.assertTrue(ok)
            self.assertEqual(reason, "disabled")
            self.assertFalse(rv.enabled())
        finally:
            os.environ.clear()
            os.environ.update(env)

    def test_outcome_to_state_mapping(self) -> None:
        self.assertEqual(rv.outcome_to_state("submitted", ""), rv.VERIFIED_SUBMITTED)
        self.assertEqual(rv.outcome_to_state("skipped", "ashby_unknown_result_after_submit"), rv.UNKNOWN_PENDING_REVIEW)
        self.assertEqual(rv.outcome_to_state("submission_unknown", ""), rv.UNKNOWN_PENDING_REVIEW)
        self.assertEqual(rv.outcome_to_state("skipped", "expired_posting"), rv.EXPIRED)
        self.assertEqual(rv.outcome_to_state("skipped", "already_applied"), rv.DUPLICATE)
        self.assertEqual(rv.outcome_to_state("failed", "form_not_ready"), rv.FAILED_RECOVERABLE)


class OverflowIntegrationTest(_TempStoreMixin, unittest.TestCase):
    def _item(self, job_id: str = "42") -> dict:
        return {"id": job_id, "url": "https://boards.greenhouse.io/acme/jobs/42", "ats": "greenhouse",
                "title": "AI Engineer", "company": "Acme"}

    def test_second_worker_is_blocked_and_submit_is_recorded(self) -> None:
        profile = {"candidateId": "MK-0001", "resumePath": ""}
        fake_driver = type("D", (), {"apply_to_job": staticmethod(lambda **kw: {"status": "submitted", "reason": "", "application_id": "app-1", "url": kw["job_url"]})})
        with patch.object(overflow, "company_guard_reason", return_value=""), \
             patch.object(overflow, "select_resume_for_job", return_value=""), \
             patch.dict(overflow._ATS_DRIVERS, {"greenhouse": fake_driver}):
            first = overflow.apply_overflow_item(page=None, item=self._item(), answer_bank={}, profile=profile, send=True,
                                                 answers_path=str(self.tmp / "unknown.json"), csv_path=self.tmp / "apps.csv")
            second = overflow.apply_overflow_item(page=None, item=self._item(), answer_bank={}, profile=profile, send=True,
                                                  answers_path=str(self.tmp / "unknown.json"), csv_path=self.tmp / "apps.csv")
        self.assertEqual(first["status"], "submitted")
        self.assertEqual(second["status"], "skipped")
        self.assertTrue(second["reason"].startswith("reservation_held"))
        row = self.store.get("MK-0001", "ats:42")
        self.assertEqual(row["state"], rv.VERIFIED_SUBMITTED)
        self.assertEqual(row["evidence"], "app-1")

    def test_closed_target_error_propagates_and_releases(self) -> None:
        profile = {"candidateId": "MK-0001"}

        def boom(**kw):
            raise RuntimeError("Page.goto: Target page, context or browser has been closed")

        fake_driver = type("D", (), {"apply_to_job": staticmethod(boom)})
        with patch.object(overflow, "company_guard_reason", return_value=""), \
             patch.object(overflow, "select_resume_for_job", return_value=""), \
             patch.dict(overflow._ATS_DRIVERS, {"greenhouse": fake_driver}):
            with self.assertRaises(RuntimeError):
                overflow.apply_overflow_item(page=None, item=self._item("77"), answer_bank={}, profile=profile,
                                             send=True, answers_path=str(self.tmp / "unknown.json"),
                                             csv_path=self.tmp / "apps.csv")
        row = self.store.get("MK-0001", "ats:77")
        self.assertEqual(row["state"], rv.FAILED_RECOVERABLE)
        self.assertEqual(row["reason"], "page_closed_pre_submit")

    def test_failed_pre_submit_is_retryable(self) -> None:
        profile = {"candidateId": "MK-0001"}
        calls = {"n": 0}

        def flaky(**kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"status": "failed", "reason": "form_not_ready", "url": kw["job_url"]}
            return {"status": "submitted", "reason": "", "application_id": "app-2", "url": kw["job_url"]}

        fake_driver = type("D", (), {"apply_to_job": staticmethod(flaky)})
        with patch.object(overflow, "company_guard_reason", return_value=""), \
             patch.object(overflow, "select_resume_for_job", return_value=""), \
             patch.dict(overflow._ATS_DRIVERS, {"greenhouse": fake_driver}):
            r1 = overflow.apply_overflow_item(page=None, item=self._item("88"), answer_bank={}, profile=profile, send=True,
                                              answers_path=str(self.tmp / "unknown.json"), csv_path=self.tmp / "apps.csv")
            r2 = overflow.apply_overflow_item(page=None, item=self._item("88"), answer_bank={}, profile=profile, send=True,
                                              answers_path=str(self.tmp / "unknown.json"), csv_path=self.tmp / "apps.csv")
        self.assertEqual(r1["status"], "failed")
        self.assertEqual(r2["status"], "submitted")


if __name__ == "__main__":
    unittest.main()
