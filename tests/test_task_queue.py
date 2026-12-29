"""Tests for the durable SQLite orchestration task queue."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.orchestration.task_queue import TaskQueue


class TaskQueueTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.q = TaskQueue(Path(self._tmp.name) / "tasks.sqlite")

    def test_enqueue_idempotency_and_stats(self):
        t1 = self.q.enqueue("SUBMIT_APPLICATION", candidate_id="MK-0003", job_id="job-1", platform="ats", idempotency_key="MK-0003:job-1:submit")
        t2 = self.q.enqueue("SUBMIT_APPLICATION", candidate_id="MK-0003", job_id="job-1", platform="ats", idempotency_key="MK-0003:job-1:submit")
        self.assertEqual(t1, t2)
        stats = self.q.stats()
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["by_status"]["PENDING"], 1)
        self.assertEqual(stats["by_type"]["SUBMIT_APPLICATION"], 1)

    def test_claim_is_exclusive_and_fenced(self):
        self.q.enqueue("FILL_APPLICATION", candidate_id="MK-0002", job_id="j1")
        a = self.q.claim("worker-a", lease_seconds=60)
        b = self.q.claim("worker-b", lease_seconds=60)
        self.assertIsNotNone(a)
        self.assertIsNone(b)
        self.assertEqual(a["status"], "RUNNING")
        self.assertEqual(a["attempt"], 1)
        # wrong worker cannot renew or complete
        self.assertFalse(self.q.renew_lease(a["task_id"], "worker-b"))
        self.assertFalse(self.q.complete(a["task_id"], "worker-b"))
        self.assertTrue(self.q.renew_lease(a["task_id"], "worker-a"))
        self.assertTrue(self.q.complete(a["task_id"], "worker-a", status="CONFIRMED"))

    def test_retry_on_failure_and_exhaustion(self):
        tid = self.q.enqueue("OPEN_APPLICATION", candidate_id="MK-0002", max_attempts=2)
        self.assertIsNotNone(self.q.claim("w1"))
        self.assertEqual(self.q.fail(tid, "w1", error_category="NETWORK_TIMEOUT", retry_eligible=True, backoff_seconds=0), "RETRY_WAIT")
        # due immediately
        t2 = self.q.claim("w2")
        self.assertEqual(t2["task_id"], tid)
        self.assertEqual(t2["attempt"], 2)
        self.assertEqual(self.q.fail(tid, "w2", error_category="NETWORK_TIMEOUT", retry_eligible=True), "FAILED")
        self.assertIsNone(self.q.claim("w3"))

    def test_non_retryable_failure_goes_failed(self):
        tid = self.q.enqueue("OPEN_APPLICATION")
        self.q.claim("w1")
        self.assertEqual(self.q.fail(tid, "w1", error_category="CAPTCHA_REQUIRED", retry_eligible=False), "FAILED")

    def test_lease_expiry_requeues_normal_task(self):
        tid = self.q.enqueue("FILL_APPLICATION")
        self.q.claim("w1", lease_seconds=-1)  # already expired
        res = self.q.reclaim_expired()
        self.assertEqual(res["requeued"], 1)
        row = self.q.get(tid)
        self.assertEqual(row["status"], "RETRY_WAIT")
        self.assertIsNone(row["worker_id"])

    def test_submission_intent_lease_expiry_is_never_retried(self):
        tid = self.q.enqueue("SUBMIT_APPLICATION", candidate_id="MK-0003", job_id="j1", idempotency_key="MK-0003:j1")
        self.assertIsNotNone(self.q.claim("w1", lease_seconds=-1))
        self.assertTrue(self.q.mark_submission_intent(tid, "w1", evidence_ref="intent.json"))
        self.assertEqual(self.q.get(tid)["status"], "SUBMISSION_INTENT")
        res = self.q.reclaim_expired()
        self.assertEqual(res["submission_unknown"], 1)
        self.assertEqual(self.q.get(tid)["status"], "SUBMISSION_UNKNOWN")
        self.assertFalse(self.q.mark_submission_intent(tid, "w1"))
        # cannot be claimed or retried, and failure after intent remains unknown
        self.assertIsNone(self.q.claim("w2"))
        self.assertEqual(self.q.fail(tid, "w1", error_category="X"), None)

    def test_complete_after_intent_and_submission_unknown(self):
        tid = self.q.enqueue("SUBMIT_APPLICATION")
        self.q.claim("w1")
        self.assertTrue(self.q.mark_submission_intent(tid, "w1"))
        self.assertTrue(self.q.complete(tid, "w1", status="CONFIRMED", evidence_ref="proof.png"))
        row = self.q.get(tid)
        self.assertEqual(row["status"], "CONFIRMED")
        self.assertEqual(row["evidence_ref"], "proof.png")

    def test_submission_failure_before_intent_can_retry_but_after_intent_is_unknown(self):
        tid = self.q.enqueue("SUBMIT_APPLICATION")
        self.q.claim("w1")
        # failed while RUNNING (before intent) with retry eligible -> RETRY_WAIT
        self.assertEqual(self.q.fail(tid, "w1", error_category="FORM_CHANGED", retry_eligible=True, backoff_seconds=0), "RETRY_WAIT")
        self.assertIsNotNone(self.q.claim("w2"))
        self.q.mark_submission_intent(tid, "w2")
        self.assertEqual(self.q.fail(tid, "w2", error_category="BROWSER_CRASH"), "SUBMISSION_UNKNOWN")

    def test_priority_and_candidate_filter(self):
        low = self.q.enqueue("MATCH_CANDIDATE", candidate_id="MK-0002", priority=0)
        high = self.q.enqueue("MATCH_CANDIDATE", candidate_id="MK-0003", priority=5)
        t = self.q.claim("w1")
        self.assertEqual(t["task_id"], high)
        t2 = self.q.claim("w1", candidate_id="MK-0002")
        self.assertEqual(t2["task_id"], low)

    def test_cancel(self):
        tid = self.q.enqueue("DISCOVER_JOBS")
        self.assertTrue(self.q.cancel(tid, reason="owner_stop"))
        self.assertEqual(self.q.get(tid)["status"], "CANCELLED")
        self.assertIsNone(self.q.claim("w1"))


if __name__ == "__main__":
    unittest.main()
