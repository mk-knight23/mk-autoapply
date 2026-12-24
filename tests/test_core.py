"""Unit tests for MK Auto Apply V2 core modules, drivers, and orchestrator."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common import answers, cover_letters, logger, queue_state, throttle
from core.common.browser import get_context
from core.platforms import wellfound, ziprecruiter
from core.platforms.ats import greenhouse, lever
from core.platforms.wellfound import external_client
from scripts import run as run_script
from scripts.ops import summary as summary_script


@contextmanager
def _isolated_temp_cwd():
    """Run a test in a temporary working directory so root STOP/locks never interfere."""
    prev_cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            yield Path(tmp)
        finally:
            os.chdir(prev_cwd)


class TestAnswers(unittest.TestCase):
    def test_normalize_and_exact_lookup(self) -> None:
        bank = {
            "How many years of experience do you have with React?": "5",
            "Blank Question?": "",
        }
        self.assertEqual(
            answers.normalize("  How many YEARS of experience, do you have with React?! "),
            "how many years of experience do you have with react",
        )
        self.assertEqual(
            answers.lookup("how many years of experience do you have with react", bank),
            "5",
        )
        self.assertIsNone(answers.lookup("Blank Question?", bank))

    def test_fuzzy_lookup_and_record_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ans_path = Path(tmp) / "answers.json"
            bank = {"Are you authorized to work in the United States?": "Yes"}

            self.assertEqual(
                answers.lookup("Are you authorized to work in United States?", bank),
                "Yes",
            )
            self.assertIsNone(answers.lookup("Do you hold a security clearance?", bank))

            added = answers.record_unknown(
                "Do you hold a security clearance?",
                bank,
                path=str(ans_path),
            )
            self.assertTrue(added)
            self.assertEqual(bank["Do you hold a security clearance?"], "")
            persisted = json.loads(ans_path.read_text(encoding="utf-8"))
            self.assertIn("Do you hold a security clearance?", persisted)

            added_again = answers.record_unknown(
                "do you hold a security clearance",
                bank,
                path=str(ans_path),
            )
            self.assertFalse(added_again)


class TestLoggerThrottleSummary(unittest.TestCase):
    def test_csv_logging_health_and_caps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = str(tmp_dir / "applications.csv")
            health_path = str(tmp_dir / "account_health.csv")
            stop_path = tmp_dir / "STOP"

            logger.log_application(
                platform="wellfound",
                job_id="101",
                title="AI Engineer",
                company="Acme",
                url="https://wellfound.com/jobs/101",
                status="submitted",
                application_id="app-101",
                csv_path=csv_path,
            )
            logger.log_application(
                platform="wellfound",
                job_id="102",
                title="Backend Engineer",
                company="Beta",
                url="https://wellfound.com/jobs/102",
                status="skipped",
                reason="unanswered_required_question: Visa?",
                csv_path=csv_path,
            )
            logger.log_health("wellfound", "checkpoint_ok", "page_title=Wellfound", path=health_path)
            self.assertTrue(Path(health_path).exists())

            yesterday = (date.today() - timedelta(days=1)).isoformat() + "T10:00:00"
            with open(csv_path, "a", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerow(
                    [yesterday, "wellfound", "99", "Old", "OldCo", "", "submitted", "", "app-99"]
                )

            t = throttle.Throttle(
                min_delay_sec=0.0,
                max_per_day=2,
                max_per_hour=2,
                csv_path=csv_path,
                platform="wellfound",
                stop_file=str(stop_path),
            )
            self.assertEqual(t.today_count, 1)
            self.assertEqual(t.hour_count, 1)
            self.assertTrue(t.can_apply())

            # STOP file halts immediately
            stop_path.write_text("halt", encoding="utf-8")
            self.assertFalse(t.can_apply())
            stop_path.unlink()
            self.assertTrue(t.can_apply())

            t.record_apply()
            self.assertFalse(t.can_apply())

            summary_txt = summary_script.build_summary(csv_path=csv_path, target_date=date.today().isoformat())
            self.assertIn("Total submitted: 1", summary_txt)
            self.assertIn("unanswered_required_question: 1", summary_txt)

    def test_invalid_status_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                logger.log_application(
                    platform="wellfound",
                    job_id="1",
                    title="T",
                    company="C",
                    url="U",
                    status="invalid",
                    csv_path=str(Path(tmp) / "app.csv"),
                )


class TestV2Modules(unittest.TestCase):
    def test_headless_forbidden(self) -> None:
        with self.assertRaises(ValueError):
            with get_context(headless=True):
                pass

    def test_platform_package_separation(self) -> None:
        self.assertTrue(callable(wellfound.apply_to_job))
        self.assertTrue(callable(wellfound.search_jobs))
        self.assertTrue(callable(ziprecruiter.apply_to_job))
        self.assertTrue(callable(ziprecruiter.apply_from_search_pages))
        self.assertTrue(callable(greenhouse.apply_to_job))
        self.assertTrue(callable(lever.apply_to_job))

    def test_cover_letter_rotation_and_queue_state(self) -> None:
        note = cover_letters.generate(company="Acme", role="AI Engineer")
        self.assertIn("Acme", note)

        with tempfile.TemporaryDirectory() as tmp:
            qs_path = str(Path(tmp) / "queue_state.json")
            qs = queue_state.QueueState(qs_path)
            self.assertEqual(qs.completed("wellfound"), set())
            qs.mark_completed("wellfound", "777")
            qs.mark_completed("wellfound", "888")

            qs2 = queue_state.QueueState(qs_path)
            self.assertEqual(qs2.completed("wellfound"), {"777", "888"})

    def test_external_client_posts_graphql(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess_path = Path(tmp) / "session.json"
            sess_path.write_text(
                json.dumps({"cookies": {"datadome": "abc"}, "csrf_token": "csrf123"}),
                encoding="utf-8",
            )
            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_resp.json.return_value = {"data": {"jobListing": {"id": "1"}}}

            with patch.object(external_client.curl_requests, "Session") as mock_session_cls:
                mock_sess = mock_session_cls.return_value
                mock_sess.post.return_value = fake_resp
                client = external_client.WellfoundExternalClient(str(sess_path))
                res = client.graphql("JobApplicationModal", "query {}", {"jobListingId": "1"})
                self.assertEqual(res["data"]["jobListing"]["id"], "1")
                mock_sess.post.assert_called_once()


class TestWellfoundAndOrchestrator(unittest.TestCase):
    def test_remote_role_slug(self) -> None:
        from core.platforms.wellfound.driver import build_search_url
        for role in ("AI Engineer", "ai-engineer", "  AI   Engineer  "):
            self.assertEqual(build_search_url({"role": role, "location": "Remote"}, 2),
                             "https://wellfound.com/role/r/ai-engineer?remote=true&page=2")

    def test_apply_to_job_dry_run_skip_and_send(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ans_path = str(Path(tmp) / "answers.json")
            bank = {"Years of Python?": "5"}

            # 1. Red qualification blocker -> skipped
            page_red = MagicMock()
            page_red.evaluate.return_value = {
                "ok": True,
                "status": 200,
                "text": json.dumps(
                    {
                        "data": {
                            "jobListing": {
                                "id": "499",
                                "startup": {"id": "76", "name": "RedCorp"},
                                "currentUserQualificationReport": {
                                    "errors": ["NEEDS_WORK_AUTHORIZATION"]
                                },
                                "questions": [],
                            }
                        }
                    }
                ),
            }
            res_red = wellfound.apply_to_job(
                page_red, "499", bank, send=True, answers_path=ans_path, cover_letter_only=True
            )
            self.assertEqual(res_red["status"], "skipped")
            self.assertIn("red_qualification_blocker", res_red["reason"])

            # 2. Required unknown question when cover_letter_only=False -> skipped
            page_skip = MagicMock()
            page_skip.evaluate.return_value = {
                "ok": True,
                "status": 200,
                "text": json.dumps(
                    {
                        "data": {
                            "jobListing": {
                                "id": "500",
                                "startup": {"id": "77", "name": "TestCorp"},
                                "questions": [
                                    {
                                        "id": "q1",
                                        "question": "Required unknown question?",
                                        "required": True,
                                        "kind": "TEXT",
                                        "options": [],
                                    }
                                ],
                            }
                        }
                    }
                ),
            }
            res_skip = wellfound.apply_to_job(
                page_skip, "500", bank, send=True, answers_path=ans_path, cover_letter_only=False
            )
            self.assertEqual(res_skip["status"], "skipped")
            self.assertIn("unanswered_required_question", res_skip["reason"])

            # 3. Eligible job with questions when cover_letter_only=False -> dry_run ready
            page_dry = MagicMock()
            page_dry.evaluate.return_value = {
                "ok": True,
                "status": 200,
                "text": json.dumps(
                    {
                        "data": {
                            "jobListing": {
                                "id": "501",
                                "startup": {"id": "88", "name": "DryCorp"},
                                "candidateNoteRequired": True,
                                "questions": [
                                    {
                                        "id": "q2",
                                        "question": "Years of Python?",
                                        "required": True,
                                        "kind": "SELECT",
                                        "options": [{"label": "5", "value": "opt_5"}],
                                    }
                                ],
                            }
                        }
                    }
                ),
            }
            res_dry = wellfound.apply_to_job(
                page_dry, "501", bank, send=False, answers_path=ans_path, cover_letter_only=False
            )
            self.assertEqual(res_dry["status"], "ready")
            self.assertEqual(res_dry["payload"]["input"]["customQuestionAnswers"][0]["answer"], "opt_5")
            self.assertTrue(bool(res_dry["payload"]["input"]["userNote"]))

            # 4. Live send -> CreateJobApplication with currentUserHeldApplication
            page_send = MagicMock()
            page_send.evaluate.side_effect = [
                page_dry.evaluate.return_value,
                {
                    "ok": True,
                    "status": 200,
                    "text": json.dumps(
                        {
                            "data": {
                                "jobListing": {
                                    "id": "501",
                                    "currentUserApplied": True,
                                    "currentUserHeldApplication": {"id": "app-999"},
                                }
                            }
                        }
                    ),
                },
            ]
            res_send = wellfound.apply_to_job(
                page_send, "501", bank, send=True, answers_path=ans_path, cover_letter_only=False
            )
            self.assertEqual(res_send["status"], "submitted")
            self.assertEqual(res_send["application_id"], "app-999")

    def test_run_wellfound_dry_run_end_to_end_mocked_browser(self) -> None:
        with _isolated_temp_cwd() as tmp_dir:
            queue_path = tmp_dir / "wellfound.jsonl"
            csv_path = tmp_dir / "applications.csv"
            ans_path = tmp_dir / "answers.json"
            qs_path = tmp_dir / "queue_state.json"
            queue_path.write_text(
                json.dumps({"id": "42", "title": "ML Eng", "company": "Zeta", "url": "https://wellfound.com/jobs/42"})
                + "\n",
                encoding="utf-8",
            )
            ans_path.write_text(json.dumps({"Years of Python?": "5"}), encoding="utf-8")

            fake_page = MagicMock()
            fake_page.url = "https://wellfound.com/jobs"
            fake_page.locator.return_value.count.return_value = 0
            fake_page.evaluate.return_value = {
                "ok": True,
                "status": 200,
                "text": json.dumps(
                    {
                        "data": {
                            "jobListing": {
                                "id": "42",
                                "startup": {"id": "9", "name": "Zeta"},
                                "jobListingQuestions": [],
                            }
                        }
                    }
                ),
            }

            @contextmanager
            def fake_ctx(*_args, **_kwargs):
                yield MagicMock(), fake_page

            t = throttle.Throttle(min_delay_sec=0.0, max_per_day=10, csv_path=str(csv_path), stop_file=str(tmp_dir / "STOP"))
            with patch.object(run_script, "get_context", fake_ctx), patch.object(
                run_script, "log_health"
            ):
                counts = run_script.run_wellfound(
                    config={"wellfound": {"cover_letter": "rotate"}},
                    answers={"Years of Python?": "5"},
                    throttle=t,
                    send=False,
                    limit=5,
                    queue_path=str(queue_path),
                    csv_path=str(csv_path),
                    answers_path=str(ans_path),
                    profile_dir=str(tmp_dir / "user_data"),
                    queue_state_path=str(qs_path),
                )

            self.assertEqual(counts["dry_run"], 1)
            self.assertTrue(csv_path.exists())


class TestZipRecruiter(unittest.TestCase):
    def test_extract_job_id_and_apply_dry_run(self) -> None:
        jid = ziprecruiter.extract_job_id_from_url("https://www.ziprecruiter.com/c/Acme/Job/AI-Eng/-in-Remote?jid=abc123")
        self.assertEqual(jid, "abc123")

        # 1-Click Apply present -> ready on dry_run
        page_ready = MagicMock()
        already_loc = MagicMock()
        already_loc.count.return_value = 0
        btn_loc = MagicMock()
        btn_loc.count.return_value = 1
        btn_loc.inner_text.return_value = "1-Click Apply"
        one_click_wrapper = MagicMock()
        one_click_wrapper.first = btn_loc
        page_ready.locator.side_effect = [already_loc, one_click_wrapper]

        res = ziprecruiter.apply_to_job(
            page_ready,
            "https://www.ziprecruiter.com/jobs/1?jid=abc123",
            {},
            send=False,
        )
        self.assertEqual(res["status"], "ready")

        # External company site -> skipped
        page_ext = MagicMock()
        already_loc2 = MagicMock()
        already_loc2.count.return_value = 0
        btn_loc2 = MagicMock()
        btn_loc2.count.return_value = 1
        btn_loc2.inner_text.return_value = "Apply on company site"
        wrap2 = MagicMock()
        wrap2.first = btn_loc2
        page_ext.locator.side_effect = [already_loc2, wrap2]

        res_ext = ziprecruiter.apply_to_job(
            page_ext,
            "https://www.ziprecruiter.com/jobs/2?jid=ext123",
            {},
            send=False,
        )
        self.assertEqual(res_ext["status"], "skipped")
        self.assertEqual(res_ext["reason"], "unavailable_offsite_ats")

    def test_build_search_url_lk_and_cloudflare(self) -> None:
        self.assertEqual(
            ziprecruiter.extract_job_id_from_url("https://www.ziprecruiter.com/jobs-search?search=AI&lk=abc_XYZ123"),
            "abc_XYZ123",
        )
        u1 = ziprecruiter.build_search_url("AI Engineer", "United States", page_num=1, remote_only=True)
        u2 = ziprecruiter.build_search_url("AI Engineer", "United States", page_num=2, remote_only=True)
        self.assertIn("/jobs-search?", u1)
        self.assertIn("/jobs-search/2?", u2)
        self.assertIn("refine_by_location_type=remote", u2)

        cf_page = MagicMock()
        cf_page.title.return_value = "Just a moment..."
        cf_page.inner_text.return_value = "Verify you are human"
        self.assertTrue(ziprecruiter.is_cloudflare_challenge(cf_page))

        ok_page = MagicMock()
        ok_page.title.return_value = "727 Ai Engineer Jobs"
        ok_page.inner_text.return_value = "AI Engineer 1-click apply"
        self.assertFalse(ziprecruiter.is_cloudflare_challenge(ok_page))

        # Remote location normalizes to United States + refine_by_location_type=remote
        u_rem = ziprecruiter.build_search_url("AI Engineer", "Remote", page_num=1, remote_only=False)
        self.assertIn("location=United+States", u_rem)
        self.assertIn("refine_by_location_type=remote", u_rem)

        # Intent lookup & Wellfound JobListingQuestionOption
        bank = {
            "What is your expected salary?": "$120,000 USD",
            "When can you start?": "Immediately",
            "Will you now or in the future require sponsorship for employment visa status?": "Yes",
        }
        self.assertEqual(answers.lookup("What is your target compensation?", bank), "$120,000 USD")
        self.assertEqual(answers.lookup("Earliest start date?", bank), "Immediately")
        ok_wf, q_payload = wellfound.answer_questions(
            [
                {
                    "id": "q_spons",
                    "question": "Will you require visa sponsorship in the future?",
                    "required": True,
                    "kind": "SINGLE",
                    "options": [{"id": "237214", "option": "Yes"}, {"id": "237215", "option": "No"}],
                }
            ],
            bank,
            answers_path=None,
        )
        self.assertTrue(ok_wf)
        self.assertEqual(q_payload[0]["jobListingQuestionOptionId"], "237214")
        self.assertEqual(q_payload[0]["answer"], "Yes")

        # Resume track selection & ATS overflow router
        from core.common.resumes import select_resume_for_job
        from core.platforms.ats import overflow
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            ai_p = tpath / "ai.pdf"
            cl_p = tpath / "client.pdf"
            sp_p = tpath / "support.pdf"
            for f in (ai_p, cl_p, sp_p):
                f.write_bytes(b"%PDF")
            prof = {"resumeVariants": {"ai": str(ai_p), "client": str(cl_p), "support": str(sp_p)}}
            self.assertEqual(select_resume_for_job("Forward Deployed AI Engineer", prof), str(cl_p.resolve()))
            self.assertEqual(select_resume_for_job("AI Support Specialist", prof), str(sp_p.resolve()))
            self.assertEqual(select_resume_for_job("LLM Engineer", prof), str(ai_p.resolve()))

            q_out = str(tpath / "ats_overflow.jsonl")
            self.assertEqual(overflow.classify_ats("https://boards.greenhouse.io/acme/jobs/1"), "greenhouse")
            self.assertEqual(overflow.classify_ats("https://jobs.lever.co/acme/abc"), "lever")
            self.assertTrue(overflow.record_overflow_url("wellfound", "AI Eng", "Acme", "https://boards.greenhouse.io/acme/jobs/1", queue_path=q_out))
            self.assertFalse(overflow.record_overflow_url("wellfound", "AI Eng", "Acme", "https://boards.greenhouse.io/acme/jobs/1", queue_path=q_out))
            self.assertIsNotNone(ziprecruiter.driver._essay_fallback("Describe agentic systems you built", company="Acme", job_title="AI Eng"))


class TestAtsOverflow(unittest.TestCase):
    """Test scripts.run.run_ats overflow queue routing and dedupe."""

    def test_run_ats_dry_run_and_skip(self) -> None:
        from contextlib import contextmanager
        from unittest.mock import patch

        from core.common.throttle import Throttle
        from core.platforms.ats import overflow
        from scripts.run import run_ats

        with _isolated_temp_cwd() as tmp_dir:
            q_path = tmp_dir / "ats_overflow.jsonl"
            csv_path = tmp_dir / "applications.csv"
            ans_path = tmp_dir / "answers.json"
            state_path = tmp_dir / "queue_state.json"
            ans_path.write_text("{}", encoding="utf-8")

            overflow.record_overflow_url("wellfound", "AI Engineer", "Acme", "https://boards.greenhouse.io/acme/jobs/1", queue_path=str(q_path))
            overflow.record_overflow_url("ziprecruiter", "Workday Role", "Other", "https://acme.wd5.myworkdayjobs.com/job/1", queue_path=str(q_path))

            @contextmanager
            def _fake_ctx(**_kwargs):
                yield object(), object()

            throttle = Throttle(min_delay_sec=0.0, jitter_pct=0.0, max_per_day=50, csv_path=str(csv_path), platform="ats")
            with patch("scripts.run.get_context", side_effect=_fake_ctx), patch(
                "scripts.run.overflow.apply_overflow_item",
                return_value={"status": "dry_run", "reason": "", "url": "https://boards.greenhouse.io/acme/jobs/1"},
            ) as mock_apply, patch("scripts.run._acquire_ats_lock", return_value=True):
                counts = run_ats(
                    config={},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=False,
                    limit=None,
                    queue_path=str(q_path),
                    csv_path=str(csv_path),
                    answers_path=str(ans_path),
                    queue_state_path=str(state_path),
                )

            self.assertEqual(mock_apply.call_count, 1)
            self.assertEqual(counts["dry_run"], 1)
            self.assertEqual(counts["submitted"], 0)
            self.assertTrue(csv_path.exists())


class TestIndeed(unittest.TestCase):
    """Test core.platforms.indeed driver and scripts.run.run_indeed orchestration."""

    def test_build_search_url_and_extract_jk(self) -> None:
        from core.platforms import indeed

        u1 = indeed.build_search_url("AI Engineer", "Remote", page_num=1, easily_apply_only=True, fromage=14)
        self.assertIn("https://www.indeed.com/jobs?", u1)
        self.assertIn("q=AI+Engineer", u1)
        self.assertIn("l=Remote", u1)
        self.assertIn("fromage=14", u1)
        self.assertNotIn("start=", u1)

        u2 = indeed.build_search_url("LLM Engineer", "India", page_num=3, base_url="https://in.indeed.com")
        self.assertTrue(u2.startswith("https://in.indeed.com/jobs?"))
        self.assertIn("start=20", u2)

        self.assertEqual(indeed.extract_job_id_from_url("https://www.indeed.com/jobs?q=AI&vjk=3fec64d5544dc0ab"), "3fec64d5544dc0ab")
        self.assertEqual(indeed.extract_job_id_from_url("https://www.indeed.com/viewjob?jk=eeec8be5c4620670"), "eeec8be5c4620670")
        self.assertEqual(indeed._job_dedupe_key(" AI  Engineer ", "Acme AI "), indeed._job_dedupe_key("ai engineer", "acme ai"))

    def test_block_detection_and_dry_run_smartapply(self) -> None:
        from unittest.mock import MagicMock

        from core.platforms import indeed

        blocked_page = MagicMock()
        blocked_page.title.return_value = "Just a moment..."
        self.assertTrue(indeed.is_blocked(blocked_page))

        clean_page = MagicMock()
        clean_page.title.return_value = "AI Engineer Jobs | Indeed"
        clean_page.evaluate.return_value = "AI Engineer Rediantt LLC Remote"
        clean_page.locator.return_value.count.return_value = 0
        self.assertFalse(indeed.is_blocked(clean_page))

        from unittest.mock import patch as _patch

        with _patch("core.platforms.indeed.driver.company_guard_reason", return_value=""):
            res = indeed.apply_to_job(
                page=clean_page,
                target="https://smartapply.indeed.com/beta/indeedapply/applybyapplyablejobid?indeedApplyableJobId=abc",
                answer_bank={},
                profile={},
                send=False,
                job_title="AI Engineer",
                company="Rediantt LLC",
            )
        self.assertEqual(res["status"], "ready")
        self.assertTrue(res["payload"]["smartapply"])

    def test_run_indeed_dry_run_orchestration(self) -> None:
        from contextlib import contextmanager
        from unittest.mock import patch

        from core.common.throttle import Throttle
        from scripts.run import run_indeed

        with _isolated_temp_cwd() as tmp_dir:
            csv_path = tmp_dir / "applications.csv"
            state_path = tmp_dir / "queue_state.json"

            @contextmanager
            def _fake_ctx(**_kwargs):
                yield object(), object()

            def _fake_search_loop(**kwargs):
                cb = kwargs.get("on_result")
                if cb:
                    cb({
                        "job_id": "3fec64d5544dc0ab",
                        "title": "AI Engineer",
                        "company": "Rediantt LLC",
                        "url": "https://www.indeed.com/viewjob?jk=3fec64d5544dc0ab",
                        "status": "dry_run",
                        "reason": "dry_run",
                    })
                    cb({
                        "job_id": "cea77ac9a74a2619",
                        "title": "AI Engineer",
                        "company": "AIApply",
                        "url": "https://www.indeed.com/viewjob?jk=cea77ac9a74a2619",
                        "status": "skipped",
                        "reason": "unavailable_offsite_ats",
                        "offsite_url": "https://boards.greenhouse.io/aiapply/jobs/99",
                    })
                return {"submitted": 0, "skipped": 1, "failed": 0, "dry_run": 1, "blocked": ""}

            throttle = Throttle(min_delay_sec=0.0, jitter_pct=0.0, max_per_day=50, csv_path=str(csv_path), platform="indeed")
            with patch("scripts.run.get_context", side_effect=_fake_ctx), patch(
                "scripts.run.indeed.apply_from_search_pages",
                side_effect=_fake_search_loop,
            ), patch("scripts.run.overflow.record_overflow_url") as mock_overflow:
                counts = run_indeed(
                    config={"indeed": {"queries": ["AI Engineer"], "location": "Remote"}},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=False,
                    limit=5,
                    csv_path=str(csv_path),
                    queue_state_path=str(state_path),
                )

            self.assertEqual(counts["dry_run"], 1)
            self.assertEqual(counts["skipped"], 1)
            self.assertEqual(mock_overflow.call_count, 1)
            self.assertTrue(csv_path.exists())


class TestFormFillerAndNewPlatforms(unittest.TestCase):
    """Test shared form_filler, Ashby/Workable/Greenhouse/Lever ATS drivers, Dice, BuiltIn, scrape_ats_boards, and summary --detailed."""

    def test_form_filler_profile_essay_and_option_matching(self) -> None:
        from unittest.mock import MagicMock
        from core.common import form_filler

        profile = {
            "firstName": "Jane",
            "lastName": "Doe",
            "fullName": "Jane Doe",
            "email": "jane@example.com",
            "phone": "+91 9999999999",
            "linkedin": "https://linkedin.com/in/jane-doe",
        }
        self.assertEqual(form_filler.match_profile_value("LinkedIn Profile URL", profile), "https://linkedin.com/in/jane-doe")
        self.assertEqual(form_filler.match_profile_value("Your Full Name *", profile), "Jane Doe")
        essay = form_filler.essay_fallback("Why are you interested in working at Anthropic?", company="Anthropic", job_title="AI Engineer")
        self.assertIsNotNone(essay)
        self.assertIn("Anthropic", str(essay))

        self.assertTrue(form_filler._option_matches("$110,000 - $130,000", "120000"))
        self.assertTrue(form_filler._option_matches("yes, i agree", "yes"))
        self.assertTrue(form_filler._option_matches("2-4 years", "3"))
        self.assertFalse(form_filler._option_matches("female", "male"))

        fake_page = MagicMock()
        fake_page.title.return_value = "Just a moment..."
        self.assertTrue(form_filler.is_visible_captcha(fake_page))

    def test_overflow_classifies_gh_jid_and_dispatches_all_four_ats(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.platforms.ats import overflow

        self.assertEqual(overflow.classify_ats("https://careers.sofi.com/job?gh_jid=12345"), "greenhouse")
        self.assertEqual(overflow.classify_ats("https://jobs.ashbyhq.com/openai/abc/application"), "ashby")
        self.assertEqual(overflow.classify_ats("https://apply.workable.com/acme/j/XYZ/apply/"), "workable")

        fake_page = MagicMock()
        with patch.object(overflow, "company_guard_reason", return_value=""):
            for ats_name, url in (
                ("ashby", "https://jobs.ashbyhq.com/openai/123"),
                ("workable", "https://apply.workable.com/acme/j/ABC/"),
                ("greenhouse", "https://job-boards.greenhouse.io/anthropic/jobs/999"),
                ("lever", "https://jobs.lever.co/palantir/xyz"),
            ):
                mod = overflow._ATS_DRIVERS[ats_name]
                with patch.object(mod, "apply_to_job", return_value={"status": "dry_run", "reason": "send_disabled", "url": url}) as mock_fn:
                    res = overflow.apply_overflow_item(
                        fake_page,
                        {"title": "AI Engineer", "company": "TestCo", "url": url},
                        answer_bank={},
                        profile={"firstName": "Jane"},
                        send=False,
                    )
                self.assertEqual(res["status"], "dry_run")
                mock_fn.assert_called_once()

    def test_ashby_and_workable_drivers_dry_run_submit_and_captcha_halt(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.platforms.ats import ashby, workable

        body_state = {"text": "Application form — fill required details."}
        submit_btn = MagicMock()
        submit_btn.count.return_value = 1
        submit_btn.is_visible.return_value = True
        submit_btn.click.side_effect = lambda *_a, **_kw: body_state.update(
            {"text": "Thank you for applying! Your application submitted successfully."}
        )

        body_loc = MagicMock()
        body_loc.inner_text.side_effect = lambda *_a, **_kw: body_state["text"]

        fake_page = MagicMock()
        fake_page.url = "https://jobs.ashbyhq.com/openai/123/application"
        fake_page.title.return_value = "OpenAI Application"
        fake_page.evaluate.return_value = "Submit form"

        def _locator(sel: str):
            loc = MagicMock()
            low_sel = sel.lower()
            if "submit" in low_sel or "apply-button" in low_sel:
                loc.first = submit_btn
                loc.count.return_value = 1
                loc.nth.return_value = submit_btn
            elif sel == "body":
                loc.inner_text.side_effect = body_loc.inner_text.side_effect
                loc.first = body_loc
            else:
                first_m = MagicMock()
                first_m.count.return_value = 0
                first_m.is_visible.return_value = False
                loc.first = first_m
                loc.count.return_value = 0
            return loc

        fake_page.locator.side_effect = _locator

        with patch("core.platforms.ats.ashby.is_visible_captcha", return_value=False), patch(
            "core.platforms.ats.ashby.fill_form_fields", return_value=(True, 4, "")
        ):
            dry = ashby.apply_to_job(fake_page, "https://jobs.ashbyhq.com/openai/123", {}, {"fullName": "Jane Doe"}, send=False)
            live = ashby.apply_to_job(fake_page, "https://jobs.ashbyhq.com/openai/123", {}, {"fullName": "Jane Doe"}, send=True)
        self.assertEqual(dry["status"], "dry_run")
        self.assertEqual(live["status"], "submitted")

        # Reset body before workable live run; stale pre-submit confirmation text alone must not confirm
        body_state["text"] = "Application form — fill required details."
        with patch("core.platforms.ats.workable.is_visible_captcha", return_value=True):
            blocked = workable.apply_to_job(fake_page, "https://apply.workable.com/acme/j/123/", {}, {}, send=True)
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["reason"], "captcha_challenge")

        with patch("core.platforms.ats.workable.is_visible_captcha", return_value=False), patch(
            "core.platforms.ats.workable.fill_form_fields", return_value=(True, 5, "")
        ):
            w_live = workable.apply_to_job(fake_page, "https://apply.workable.com/acme/j/123/", {}, {"firstName": "Jane"}, send=True)
        self.assertEqual(w_live["status"], "submitted")

    def test_dice_and_builtin_urls_ids_and_login_guard(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.platforms import builtin, dice

        d_url = dice.build_search_url("AI Engineer", remote_only=True, easy_apply_only=True, page_num=2)
        self.assertIn("filters.workplaceTypes=Remote", d_url)
        self.assertIn("filters.easyApply=true", d_url)
        self.assertIn("page=2", d_url)
        self.assertEqual(
            dice.extract_job_id_from_url("https://www.dice.com/job-detail/11111111-2222-3333-4444-555555555555"),
            "11111111-2222-3333-4444-555555555555",
        )

        b_url = builtin.build_search_url("LLM Engineer", remote_only=True, page_num=2)
        self.assertEqual(b_url, "https://builtin.com/jobs/remote?search=LLM+Engineer&page=2")
        self.assertEqual(builtin.extract_job_id_from_url("https://builtin.com/job/ai-engineer/456789"), "456789")

        # Dice redirects to /dashboard/login on Apply click -> needs_login without bypassing
        fake_page = MagicMock()
        fake_page.url = "https://www.dice.com/dashboard/login?redirectUrl=foo"
        fake_page.evaluate.return_value = []
        apply_btn = MagicMock()
        apply_btn.count.return_value = 1
        apply_btn.is_visible.return_value = True
        fake_page.locator.return_value.first = apply_btn

        with patch("core.platforms.dice.driver.is_blocked", return_value=False):
            d_res = dice.apply_to_job(
                fake_page,
                {"url": "https://www.dice.com/job-detail/11111111-2222-3333-4444-555555555555", "title": "AI Engineer"},
                {},
                {},
            )
        self.assertEqual(d_res["status"], "blocked")
        self.assertEqual(d_res["reason"], "needs_login")

        # BuiltIn captures exposed Ashby ATS URL directly into ats_overflow.jsonl
        with tempfile.TemporaryDirectory() as tmp:
            q_file = Path(tmp) / "ats.jsonl"
            fake_bi_page = MagicMock()
            fake_bi_page.evaluate.return_value = ["https://jobs.ashbyhq.com/cohere/abc-123"]
            with patch("core.platforms.builtin.driver.is_blocked", return_value=False):
                b_res = builtin.apply_to_job(
                    fake_bi_page,
                    {"url": "https://builtin.com/job/ai-engineer/99", "title": "AI Engineer", "company": "Cohere"},
                    {},
                    {},
                    ats_queue=str(q_file),
                )
            self.assertEqual(b_res["status"], "skipped")
            self.assertEqual(b_res["reason"], "offsite_ashby_captured")
            self.assertIn("ashbyhq.com/cohere/abc-123", q_file.read_text(encoding="utf-8"))

    def test_scrape_ats_boards_matching_discovery_and_summary_detailed(self) -> None:
        from unittest.mock import MagicMock, patch
        from scripts.scrape import scrape_ats_boards
        from scripts.ops import summary
        from core.common.logger import log_application
        from core.platforms.ats.overflow import record_overflow_url

        self.assertTrue(scrape_ats_boards.matches_ai_title("Senior AI Engineer", ("ai", "llm", "agent")))
        self.assertFalse(scrape_ats_boards.matches_ai_title("Retail Store Lead", ("ai", "ml")))
        self.assertTrue(scrape_ats_boards.matches_ai_title("Staff LLM Systems Engineer", ("ai", "llm")))

        with _isolated_temp_cwd() as tmp_dir:
            q_path = tmp_dir / "ats_overflow.jsonl"
            record_overflow_url("wellfound", "AI Eng", "Anthropic", "https://boards.greenhouse.io/customco/jobs/1", queue_path=str(q_path))
            record_overflow_url("wellfound", "Agent Eng", "OpenAI", "https://jobs.ashbyhq.com/customashby/2", queue_path=str(q_path))
            discovered = scrape_ats_boards.discover_slugs_from_overflow(q_path)
            self.assertIn("customco", discovered["greenhouse"])
            self.assertIn("customashby", discovered["ashby"])

            def _mock_get(url: str, **_kwargs):
                resp = MagicMock()
                resp.status_code = 200
                if "greenhouse.io" in url:
                    resp.json.return_value = {
                        "jobs": [
                            {"title": "Applied AI Engineer", "absolute_url": "https://boards.greenhouse.io/demo/jobs/10"},
                            {"title": "Office Manager", "absolute_url": "https://boards.greenhouse.io/demo/jobs/11"},
                        ]
                    }
                elif "lever.co" in url:
                    resp.json.return_value = [{"text": "ML Platform Engineer", "applyUrl": "https://jobs.lever.co/demo/20/apply"}]
                else:
                    resp.json.return_value = {"jobs": [{"title": "Agentic AI Researcher", "applicationUrl": "https://jobs.ashbyhq.com/demo/30/application"}]}
                return resp

            with patch("scripts.scrape.scrape_ats_boards.requests.get", side_effect=_mock_get), patch(
                "scripts.scrape.scrape_ats_boards.curl_requests.get", side_effect=_mock_get
            ):
                gh = scrape_ats_boards.fetch_greenhouse_board("demo")
                lv = scrape_ats_boards.fetch_lever_board("demo")
                ab = scrape_ats_boards.fetch_ashby_board("demo")
            self.assertEqual(len(gh), 1)
            self.assertEqual(len(lv), 1)
            self.assertEqual(len(ab), 1)

            csv_path = tmp_dir / "applications.csv"
            log_application("ats", "1", "AI Eng", "OpenAI", "https://jobs.ashbyhq.com/openai/1", "submitted", "ashby_submitted", csv_path=str(csv_path))
            log_application("ats", "2", "ML Eng", "Anthropic", "https://boards.greenhouse.io/anthropic/2", "failed", "greenhouse_no_confirmation", csv_path=str(csv_path))
            rep = summary.build_summary(csv_path=str(csv_path), detailed=True)
            self.assertIn("conv=50.0%", rep)
            self.assertIn("ATS provider breakdown:", rep)
            self.assertIn("ashby: 1 submitted", rep)

    def test_wellfound_choice_option_id_matching(self) -> None:
        from core.platforms.wellfound.driver import answer_questions

        questions = [
            {
                "id": "322114",
                "kind": "MULTIPLE",
                "required": True,
                "question": "Based out of NYC or willing to relocate?",
                "options": [
                    {"id": "222706", "option": "Currently in NYC"},
                    {"id": "222707", "option": "Willing to Relocate"},
                ],
            }
        ]
        ok, payload = answer_questions(questions, answer_bank={"Are you open to relocation?": "Yes — open to international relocation"}, answers_path=None)
        self.assertTrue(ok)
        self.assertEqual(payload[0]["jobListingQuestionOptionId"], "222707")
        self.assertEqual(payload[0]["answer"], "Willing to Relocate")


    def test_ats_run_stops_when_shared_browser_closes(self) -> None:
        """A closed shared Chrome must stop the ATS run without logging failures."""
        from contextlib import contextmanager
        from unittest.mock import patch

        from core.common.throttle import Throttle
        from core.platforms.ats import overflow
        from scripts.run import run_ats

        with _isolated_temp_cwd() as tmp_dir:
            q_path = tmp_dir / "ats_overflow.jsonl"
            csv_path = tmp_dir / "applications.csv"
            state_path = tmp_dir / "queue_state.json"
            overflow.record_overflow_url("wellfound", "AI Engineer", "Acme", "https://boards.greenhouse.io/acme/jobs/1", queue_path=str(q_path))
            overflow.record_overflow_url("wellfound", "AI Engineer", "Beta", "https://boards.greenhouse.io/beta/jobs/2", queue_path=str(q_path))

            @contextmanager
            def _fake_ctx(**_kwargs):
                yield object(), object()

            throttle = Throttle(min_delay_sec=0.0, jitter_pct=0.0, max_per_day=50, csv_path=str(csv_path), platform="ats")
            boom = RuntimeError("Page.goto: Target page, context or browser has been closed")
            with patch("scripts.run.get_context", side_effect=_fake_ctx), patch(
                "scripts.run.overflow.apply_overflow_item", side_effect=boom
            ) as mock_apply, patch("scripts.run._acquire_ats_lock", return_value=True):
                counts = run_ats(
                    config={},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=True,
                    limit=None,
                    queue_path=str(q_path),
                    csv_path=str(csv_path),
                    answers_path=str(tmp_dir / "answers.json"),
                    queue_state_path=str(state_path),
                )
            self.assertEqual(mock_apply.call_count, 1)
            self.assertEqual(counts["failed"], 0)
            self.assertFalse(csv_path.exists())

    def test_screening_rules_for_degree_and_residence(self) -> None:
        from core.common import form_filler as ff

        profile = {
            "country": "India",
            "graduationYear": "2022",
            "degree": "B.Tech in Computer Science and Engineering",
        }
        self.assertEqual(ff.resolve_field_answer("Degree*", {}, profile), "Bachelors Degree")
        self.assertEqual(ff.resolve_field_answer("Degree", {}, profile), "Bachelors Degree")
        self.assertEqual(ff.resolve_field_answer("Discipline*", {}, profile), "Computer Science and Engineering")
        self.assertEqual(ff.resolve_field_answer("End date year*", {}, profile), "2022")
        self.assertEqual(
            ff.resolve_field_answer("What U.S State do you currently reside in? *", {}, profile),
            "Outside US (India)",
        )
        self.assertEqual(
            ff.resolve_field_answer("State or Canadian Province/ Territory of Residence*", {}, profile),
            "Outside US (India)",
        )
        self.assertEqual(
            ff.resolve_field_answer(
                'If you are currently based in United States, please confirm your current state of residence. '
                'If you are based outside of the United States, select "I am not located in the United States".*',
                {},
                profile,
            ),
            "I am not located in the United States",
        )
        # UI hints appended by custom ATS forms must not hide the question.
        self.assertIn("Pune", ff.resolve_field_answer("Location * (required)", {}, profile) or "")

    def test_cover_letter_uses_profile_not_placeholders(self) -> None:
        from core.common import cover_letters

        profile = {
            "fullName": "Kazi Musharraf",
            "yearsOfExperience": "3",
            "currentCompany": "Independent AI & Digital Solutions",
            "portfolio": "https://mkazi.live/",
            "github": "https://github.com/mk-knight23",
        }
        for _ in range(20):
            text = cover_letters.generate(company="Acme", role="AI Engineer", profile=profile)
            self.assertNotIn("your name", text)
            self.assertNotIn("your portfolio URL", text)
            self.assertNotIn("your GitHub URL", text)
            self.assertNotIn("team team", text)
            self.assertIn("Acme", text)
            self.assertTrue(
                "Independent AI & Digital Solutions" in text or "3 years" in text or "mkazi.live" in text or "mk-knight23" in text,
                text,
            )

    def test_combo_helpers_do_not_read_stale_options(self) -> None:
        """_menu_options must only return options from a visible react-select menu/listbox."""
        from core.common import form_filler as ff

        class _FakeLocator:
            def __init__(self, count: int) -> None:
                self._count = count

            def count(self) -> int:
                return self._count

            def __getattr__(self, name):
                raise AssertionError(f"unexpected locator call: {name}")

        class _FakeScope:
            def __init__(self, counts: dict[str, int]) -> None:
                self._counts = counts

            def locator(self, selector: str):
                loc = _FakeLocator(self._counts.get(selector, 0))
                return loc

        # No open menu and no visible listbox -> zero options, never a page-wide sweep.
        scope = _FakeScope({})
        opts = ff._menu_options(scope)
        self.assertEqual(opts.count(), 0)
        # A visible listbox is the only fallback source.
        scope2 = _FakeScope({'[role="listbox"]:visible': 1})
        self.assertEqual(ff._menu_options(scope2).count(), 0)


    def test_truthful_eligibility_rules(self) -> None:
        from core.common import form_filler as ff

        profile = {"country": "India", "city": "Remote", "cgpa": "8.5/10"}
        cases = {
            "GPA (Undergraduate)*": "8.5/10",
            "Please select the state in which you currently reside*": "Outside US (India)",
            "What is your preferred location?*": "Remote",
            "Applicant Privacy Acknowledgement *": "Yes",
            "Are you currently an employee at Dataiku?*": "No",
            "Have you previously worked at or consulted for GitLab?*": "No",
            "Would you need a visa / work permit for the role in the location you are applying for? *": "Yes",
            "Are you able to work onsite in our Mountain View, CA office? (5 days in-office required)*": "No",
            "Are you open to working 3 days from one of our office hubs in NYC, NJ, CA, WA?*": "No",
            "Can you meet the 3x per week in-office requirement for this role in Kuwait? This is required. *": "No",
        }
        for q, expected in cases.items():
            self.assertEqual(ff.resolve_field_answer(q, {}, profile), expected, q)
        # Office questions unrelated to availability must not be answered.
        self.assertIsNone(ff.resolve_field_answer("Do you have office experience?", {}, profile))

    def test_expired_posting_detection(self) -> None:
        from core.common import form_filler as ff

        class _Loc:
            def __init__(self, text: str) -> None:
                self._text = text

            @property
            def first(self):
                return self

            def inner_text(self, timeout=None) -> str:
                return self._text

        class _Page:
            def __init__(self, title: str, text: str) -> None:
                self._title = title
                self._text = text

            def title(self) -> str:
                return self._title

            def locator(self, _sel: str):
                return _Loc(self._text)

        self.assertTrue(
            ff.is_expired_posting(_Page("Jobs at Verkada", "The job you are looking for is no longer open. Current openings at Verkada"))
        )
        self.assertTrue(
            ff.is_expired_posting(
                _Page("Not found – 404 error", "Sorry, we couldn't find anything here. The job posting you're looking for might have closed, or it has been removed. (404 error).")
            )
        )
        self.assertTrue(ff.is_expired_posting(_Page("Jobs", "Job not found The job you requested was not found. View all open positions")))
        self.assertFalse(
            ff.is_expired_posting(_Page("Job Application for Staff Machine Learning Engineer at Babylist", "First Name* Last Name* Email*"))
        )

    def test_ats_retry_gate_for_unanswerable_required_fields(self) -> None:
        """A blank required question nobody can answer must not be retried every run."""
        from contextlib import contextmanager
        from unittest.mock import patch

        from core.common.throttle import Throttle
        from core.platforms.ats import overflow
        from scripts.run import run_ats

        with _isolated_temp_cwd() as tmp_dir:
            q_path = tmp_dir / "ats_overflow.jsonl"
            csv_path = tmp_dir / "applications.csv"
            state_path = tmp_dir / "queue_state.json"
            overflow.record_overflow_url("wellfound", "AI Engineer", "Acme", "https://boards.greenhouse.io/acme/jobs/1", queue_path=str(q_path))
            csv_path.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-15T10:00:00,ats,abc123,AI Engineer,Acme,https://boards.greenhouse.io/acme/jobs/1,"
                "skipped,required_field_empty: Qqq unknown zzz question?,2026\n",
                encoding="utf-8",
            )
            # Point the queue item at the same job_id the ledger row used.
            q_path.write_text(
                json.dumps({"ats": "greenhouse", "source": "test", "title": "AI Engineer", "company": "Acme",
                            "url": "https://gracehopper.example.test/jobs/1", "id": "abc123"}) + "\n",
                encoding="utf-8",
            )

            @contextmanager
            def _fake_ctx(**_kwargs):
                yield object(), object()

            throttle = Throttle(min_delay_sec=0.0, jitter_pct=0.0, max_per_day=50, csv_path=str(csv_path), platform="ats")
            with patch("scripts.run.get_context", side_effect=_fake_ctx), patch(
                "scripts.run.overflow.apply_overflow_item", return_value={"status": "dry_run", "reason": ""}
            ) as mock_apply, patch("scripts.run._acquire_ats_lock", return_value=True):
                run_ats(
                    config={},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=False,
                    limit=None,
                    queue_path=str(q_path),
                    csv_path=str(csv_path),
                    answers_path=str(tmp_dir / "answers.json"),
                    queue_state_path=str(state_path),
                )
            self.assertEqual(mock_apply.call_count, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)


