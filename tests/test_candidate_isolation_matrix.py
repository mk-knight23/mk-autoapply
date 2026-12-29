"""Consolidated multi-candidate isolation regression matrix (synthetic data only).

Covers the identity-isolation cases required before any live operation: same employer/job,
simultaneous queues, wrong resume, wrong browser session/port, cross-candidate file access,
cross-candidate receipts, candidate switching, restart recovery, candidate vs global STOP,
and wrong Gmail account authentication.
"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import (  # noqa: E402
    OWNER_CANDIDATE_ID,
    CandidateRegistry,
    safe_resolve_under,
)
from core.common import company_guard, resumes  # noqa: E402
from core.common.queue_state import QueueState  # noqa: E402

HANDLER_SRC = Path("/Users/mkazi/Documents/ChatGPT/MK-AutoApply/mk-handler-pilot/src")
if str(HANDLER_SRC) not in sys.path:
    sys.path.insert(0, str(HANDLER_SRC))


def _two_candidates(tmp: Path, *, daily_limit: int = 5) -> tuple[CandidateRegistry, str, str]:
    reg = CandidateRegistry(data_dir=tmp / "data", repo_root=tmp)
    reg.create_candidate(
        full_name="Synthetic Owner",
        candidate_id=OWNER_CANDIDATE_ID,
        is_owner=True,
        daily_limit=daily_limit,
        profile={"country": "India", "city": "Pune", "yearsOfExperience": "4+"},
    )
    reg.create_candidate(
        full_name="Synthetic Candidate Two",
        candidate_id="MK-0002",
        daily_limit=daily_limit,
        profile={"country": "India", "city": "Pune", "yearsOfExperience": "4+"},
    )
    return reg, OWNER_CANDIDATE_ID, "MK-0002"


def _append_receipt(path: Path, application_id: str, job_id: str = "J1", company: str = "SameCo", domain: str = "example.com") -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(
            f"2026-12-23T10:00:00+00:00,ats,{job_id},Synthetic Role,{company},"
            f"https://{domain}/{job_id},submitted,,{application_id}\n"
        )


class CandidateIsolationMatrixTests(unittest.TestCase):
    def test_same_employer_and_same_job_for_two_candidates_is_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)

            _append_receipt(ctx1.csv_path, "A-1", job_id="SAME-JOB-1", company="SameCo", domain="sameco")
            _append_receipt(ctx2.csv_path, "B-1", job_id="OTHER-JOB-1", company="OtherCo", domain="otherco")

            company_guard.clear_company_cache()
            self.assertEqual(
                company_guard.guard_reason("SameCo", ctx1.csv_path, title="Synthetic Role", url="https://sameco.example.com/SAME-JOB-1"),
                company_guard.BLOCK_REASON,
            )
            self.assertEqual(
                company_guard.guard_reason("SameCo", ctx2.csv_path, title="Synthetic Role", url="https://sameco.example.com/SAME-JOB-1"),
                "",
            )

            # A second receipt for the same candidate must not appear in the other ledger.
            _append_receipt(ctx2.csv_path, "B-2", job_id="SAME-JOB-2", company="OtherCo", domain="otherco")
            self.assertIn("B-2", ctx2.csv_path.read_text(encoding="utf-8"))
            self.assertNotIn("B-2", ctx1.csv_path.read_text(encoding="utf-8"))
            self.assertEqual(len(ctx1.csv_path.read_text(encoding="utf-8").splitlines()), 2)  # header + A-1
            self.assertEqual(len(ctx2.csv_path.read_text(encoding="utf-8").splitlines()), 3)  # header + B-1 + B-2

    def test_simultaneous_queue_processing_is_per_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)
            q1 = QueueState(ctx1.queue_state_path)
            q2 = QueueState(ctx2.queue_state_path)

            def worker(q: QueueState, prefix: str) -> None:
                for index in range(50):
                    q.mark_completed("indeed", f"{prefix}-{index}")

            threads = [threading.Thread(target=worker, args=(q1, "A")), threading.Thread(target=worker, args=(q2, "B"))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(len(q1.completed("indeed")), 50)
            self.assertEqual(len(q2.completed("indeed")), 50)
            self.assertTrue(all(job_id.startswith("A-") for job_id in q1.completed("indeed")))
            self.assertTrue(all(job_id.startswith("B-") for job_id in q2.completed("indeed")))
            self.assertFalse(q1.completed("indeed") & q2.completed("indeed"))

    def test_wrong_resume_selection_never_uses_other_candidates_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            root = Path(tmp)
            resume_a = root / "owner-only.pdf"
            resume_b = root / "candidate-two.pdf"
            resume_a.write_bytes(b"%PDF-1.4\n% owner synthetic\n")
            resume_b.write_bytes(b"%PDF-1.4\n% candidate two synthetic\n")

            reg.upload_resume(cid1, resume_a, variant="default")
            reg.upload_resume(cid2, resume_b, variant="default")

            profile_b = reg.get_context(cid2).load_profile()
            selected_b = resumes.select_resume_for_job("Data Engineer", profile_b)
            self.assertTrue(selected_b.startswith(str(reg.workspace_for(cid2))))
            self.assertTrue(selected_b.endswith("default.pdf"))
            self.assertNotEqual(selected_b, str(resume_a.resolve()))
            self.assertNotIn(cid1, selected_b)

            # A candidate with no resume must never fall back to another candidate's file.
            reg.create_candidate(full_name="Synthetic Candidate Three", candidate_id="MK-0003", daily_limit=1)
            profile_c = reg.get_context("MK-0003").load_profile()
            self.assertEqual(resumes.select_resume_for_job("Data Engineer", profile_c), "")

    def test_wrong_browser_session_and_port_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)

            self.assertNotEqual(ctx1.cdp_port, ctx2.cdp_port)
            self.assertNotEqual(ctx1.browser_data_dir, ctx2.browser_data_dir)
            self.assertNotEqual(ctx1.workspace_dir, ctx2.workspace_dir)
            self.assertNotEqual(ctx1.csv_path, ctx2.csv_path)

            with self.assertRaises(ValueError):
                safe_resolve_under(ctx2.workspace_dir, "..", cid1, "profile.json")
            with self.assertRaises(ValueError):
                safe_resolve_under(ctx2.workspace_dir, cid1, "..", "..", "etc", "passwd")

    def test_cross_candidate_file_access_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)

            _append_receipt(ctx1.csv_path, "A-ONLY", company="OnlyA")
            _append_receipt(ctx2.csv_path, "B-ONLY", company="OnlyB")

            self.assertIn("A-ONLY", ctx1.csv_path.read_text(encoding="utf-8"))
            self.assertNotIn("A-ONLY", ctx2.csv_path.read_text(encoding="utf-8"))
            self.assertIn("B-ONLY", ctx2.csv_path.read_text(encoding="utf-8"))
            self.assertNotIn("B-ONLY", ctx1.csv_path.read_text(encoding="utf-8"))

            # No candidate workspace may resolve into another candidate's workspace.
            with self.assertRaises(ValueError):
                safe_resolve_under(ctx2.workspace_dir, "..", cid1, "applications.csv")
            self.assertNotEqual(ctx1.workspace_dir, ctx2.workspace_dir)

    def test_candidate_switching_during_execution_binds_to_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx_a = reg.get_context(cid1)
            _ = reg.get_context(cid2)  # simulate switching during a run

            self.assertIn(cid1, str(ctx_a.workspace_dir))
            self.assertEqual(ctx_a.csv_path, reg.workspace_for(cid1) / "applications.csv")
            self.assertNotEqual(ctx_a.cdp_port, reg.get_context(cid2).cdp_port)
            with self.assertRaises(FrozenInstanceError):
                ctx_a.cdp_port = 9999  # type: ignore[mock]

    def test_restart_recovery_preserves_candidate_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)
            _append_receipt(ctx2.csv_path, "B-RESTART")
            q2 = QueueState(ctx2.queue_state_path)
            q2.mark_completed("indeed", "RESTART-JOB")

            reopened = CandidateRegistry(data_dir=Path(tmp) / "data", repo_root=Path(tmp))
            ctx2b = reopened.get_context(cid2)
            self.assertEqual(ctx2b.cdp_port, ctx2.cdp_port)
            self.assertEqual(ctx2b.workspace_dir, ctx2.workspace_dir)
            self.assertIn("B-RESTART", ctx2b.csv_path.read_text(encoding="utf-8"))
            self.assertEqual(QueueState(ctx2b.queue_state_path).completed("indeed"), {"RESTART-JOB"})
            self.assertEqual(QueueState(ctx1.queue_state_path).completed("indeed"), set())

    def test_candidate_specific_stop_does_not_stop_other_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)

            (ctx1.workspace_dir / "STOP").write_text("candidate stop\n", encoding="utf-8")
            self.assertTrue(ctx1.is_stopped())
            self.assertFalse(ctx2.is_stopped())

            (ctx1.workspace_dir / "STOP").unlink()
            (ctx2.workspace_dir / "PAUSE").write_text("candidate pause\n", encoding="utf-8")
            self.assertFalse(ctx1.is_stopped())
            self.assertTrue(ctx2.is_stopped())

    def test_global_stop_stops_both_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, cid1, cid2 = _two_candidates(Path(tmp))
            ctx1 = reg.get_context(cid1)
            ctx2 = reg.get_context(cid2)
            data_dir = Path(tmp) / "data"

            self.assertFalse(ctx1.is_stopped(data_dir))
            self.assertFalse(ctx2.is_stopped(data_dir))

            (data_dir / "STOP").write_text("global stop\n", encoding="utf-8")
            self.assertTrue(ctx1.is_stopped(data_dir))
            self.assertTrue(ctx2.is_stopped(data_dir))

    def test_wrong_gmail_account_is_never_matched_as_candidate_evidence(self) -> None:
        try:
            from gmail_handler import reconcile
        except ModuleNotFoundError as exc:  # sibling mk-gmail-handler checkout not installed
            self.skipTest(f"sibling gmail_handler package unavailable: {exc}")

        account_a = "candidate-a@example.invalid"
        account_b = "candidate-b@example.invalid"
        local = [
            {"gmail_message_id": "a1", "account": account_a},
            {"gmail_message_id": "b1", "account": account_b},
        ]
        sent = [
            {"gmail_message_id": "a1", "account": account_a},
            {"gmail_message_id": "b1", "account": account_b},
        ]
        report = reconcile.reconcile(local, sent, account=account_a)
        counts = report["counts"]
        self.assertEqual(counts["matched"], 1)
        self.assertEqual(counts["account_mismatch_local"], 1)
        self.assertEqual(counts["account_mismatch_sent"], 1)

        # The other account's evidence must not be reported as a candidate receipt.
        matched_rows = report.get("matched") or []
        matched_ids = {str(row.get("gmail_message_id") or row.get("id") or "") for row in matched_rows}
        self.assertNotIn("b1", matched_ids)


if __name__ == "__main__":
    unittest.main()
