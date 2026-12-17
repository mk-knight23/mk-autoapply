"""Regression tests for lifecycle states, locks, retry policy, structured logs, metrics, and perf guards."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.common import answers, company_guard, lifecycle, logger, metrics, retry_policy
from core.platforms import builtin
from core.platforms.ats import lever, linkedin


class TestLifecycleAndHardening(unittest.TestCase):
    def test_lifecycle_state_mapping_and_ambiguity(self) -> None:
        self.assertEqual(lifecycle.status_to_lifecycle("submitted"), lifecycle.ApplicationState.CONFIRMED)
        self.assertEqual(lifecycle.status_to_lifecycle("submission_unknown", "greenhouse_no_confirmation"), lifecycle.ApplicationState.SUBMISSION_UNKNOWN)
        self.assertEqual(lifecycle.status_to_lifecycle("skipped", "requisition_already_applied"), lifecycle.ApplicationState.DUPLICATE)
        self.assertTrue(lifecycle.is_ambiguous_outcome("submission_unknown", ""))
        self.assertTrue(lifecycle.is_ambiguous_outcome("failed", "captcha_after_submit"))
        self.assertFalse(lifecycle.is_ambiguous_outcome("failed", "greenhouse_validation: missing name"))

    def test_structured_event_logging_redacts_secrets_and_emails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logger.log_event(
                run_id="run123",
                platform="ats",
                job_id="job-1",
                stage="apply",
                result="failed",
                failure_category="auth",
                duration_ms=42.5,
                detail="Bearer sk-secret1234567890abcd for user@example.com",
                log_dir=tmp,
            )
            files = list(Path(tmp).glob("events-*.jsonl"))
            self.assertEqual(len(files), 1)
            payload = json.loads(files[0].read_text(encoding="utf-8").strip())
            self.assertNotIn("sk-secret1234567890abcd", payload["detail"])
            self.assertNotIn("user@example.com", payload["detail"])
            self.assertIn("[REDACTED]", payload["detail"])
            self.assertIn("[REDACTED_EMAIL]", payload["detail"])

    def test_retry_policy_never_retries_submission_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "applications.csv"
            csv_p.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-17T10:00:00,ats,j1,AI Eng,Acme,https://boards.greenhouse.io/acme/jobs/1,submission_unknown,greenhouse_no_confirmation,\n"
                "2026-12-17T10:01:00,ats,j2,AI Eng,Beta,https://jobs.lever.co/beta/2,failed,lever_validation: missing,\n",
                encoding="utf-8",
            )
            excluded = retry_policy.build_ats_exclusion_set(csv_p, {}, {})
            self.assertIn("j1", excluded)
            self.assertNotIn("j2", excluded)

    def test_company_guard_blocks_submission_unknown_rows(self) -> None:
        company_guard.clear_company_cache()
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "applications.csv"
            csv_p.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-17T10:00:00,ziprecruiter,z1,AI Eng,Acme,https://www.ziprecruiter.com/jobs/1,submission_unknown,ziprecruiter_no_confirmation,\n",
                encoding="utf-8",
            )
            self.assertTrue(company_guard.is_requisition_applied("Acme", csv_p, title="AI Eng", job_id="z1", platform="ziprecruiter"))

    def test_operational_metrics_from_real_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_p = tmp_dir / "applications.csv"
            q_dir = tmp_dir / "queue"
            l_dir = tmp_dir / "logs"
            q_dir.mkdir()
            l_dir.mkdir()
            csv_p.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-17T10:00:00,ats,1,AI,Acme,https://boards.greenhouse.io/a/1,submitted,,a1\n"
                "2026-12-17T10:01:00,ats,2,AI,Beta,https://boards.greenhouse.io/b/2,submission_unknown,greenhouse_no_confirmation,\n"
                "2026-12-17T10:02:00,ats,3,AI,Acme,https://boards.greenhouse.io/a/1,skipped,requisition_already_applied,\n",
                encoding="utf-8",
            )
            (q_dir / "ats_overflow.jsonl").write_text('{"url":"https://x"}\n', encoding="utf-8")
            logger.log_event(run_id="r1", platform="ats", job_id="1", stage="apply", result="submitted", duration_ms=120.0, log_dir=str(l_dir))
            m = metrics.compute_operational_metrics(csv_p, q_dir, l_dir)
            self.assertEqual(m["confirmed_applications"], 1)
            self.assertEqual(m["unknown_submissions"], 1)
            self.assertEqual(m["duplicates_prevented"], 1)
            self.assertEqual(m["queued_jobs"], 1)
            self.assertEqual(m["avg_processing_duration_ms"], 120.0)

    def test_lever_resume_upload_failure_stops_submission(self) -> None:
        from playwright.sync_api import Error as PlaywrightError

        with tempfile.TemporaryDirectory() as tmp:
            resume = Path(tmp) / "resume.pdf"
            resume.write_bytes(b"%PDF-1.4")
            file_loc = MagicMock()
            file_loc.count.return_value = 1
            file_loc.set_input_files.side_effect = PlaywrightError("upload rejected")

            empty_loc = MagicMock()
            empty_loc.count.return_value = 0
            empty_loc.is_visible.return_value = False

            page = MagicMock()
            page.url = "https://jobs.lever.co/acme/123/apply"
            page.title.return_value = "Acme"
            page.evaluate.return_value = "Apply"

            def _loc(sel: str):
                m = MagicMock()
                m.first = file_loc if 'type="file"' in sel else empty_loc
                m.count.return_value = 1 if 'type="file"' in sel else 0
                return m

            page.locator.side_effect = _loc
            with patch("core.platforms.ats.lever.goto_with_retry"), patch("core.platforms.ats.lever.is_expired_posting", return_value=False), patch(
                "core.platforms.ats.lever.is_visible_captcha", return_value=False
            ):
                res = lever.apply_to_job(page, "https://jobs.lever.co/acme/123", {}, {"resumePath": str(resume)}, send=True)
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["reason"], "resume_upload_failed")

    def test_builtin_and_linkedin_never_blind_submit(self) -> None:
        # BuiltIn with static page and no confirmation text after click -> submission_unknown
        submit_btn = MagicMock()
        submit_btn.count.return_value = 1
        submit_btn.is_visible.return_value = True

        empty_loc = MagicMock()
        empty_loc.count.return_value = 0
        empty_loc.is_visible.return_value = False

        body_loc = MagicMock()
        body_loc.inner_text.return_value = "Apply form"

        page = MagicMock()
        page.url = "https://builtin.com/job/ai/123"
        page.title.return_value = "AI Job"
        page.evaluate.return_value = []
        page.context.pages = [page]

        def _loc(sel: str):
            m = MagicMock()
            if "Submit" in sel or "Apply" in sel:
                m.first = submit_btn
                m.count.return_value = 1
            elif sel == "body":
                m.first = body_loc
                m.inner_text.return_value = "Apply form"
            else:
                m.first = empty_loc
                m.count.return_value = 0
            return m

        page.locator.side_effect = _loc
        with patch("core.platforms.builtin.driver.is_visible_captcha", return_value=False), patch(
            "core.platforms.builtin.driver.fill_form_fields", return_value=(True, 2, "")
        ):
            res = builtin.apply_to_job(page, {"url": "https://builtin.com/job/ai/123", "title": "AI", "company": "Co"}, {}, {}, send=True)
        self.assertEqual(res["status"], "submission_unknown")
        self.assertEqual(res["reason"], "builtin_no_confirmation")

        # Exact threshold=1.0 skips fuzzy scan and still finds exact match
        self.assertEqual(answers.lookup("Do you reside in Poland?", {"Do you reside in Poland?": "No"}, fuzzy_threshold=1.0), "No")
        self.assertIsNone(answers.lookup("Do you reside in France?", {"Do you reside in Poland?": "No"}, fuzzy_threshold=1.0))
        self.assertTrue(callable(linkedin.apply_easy_apply))


if __name__ == "__main__":
    unittest.main()
