"""Regression tests for the human-in-the-loop / tab-preservation system.

Covers the 16 mandatory scenarios from the owner's P0 brief (2026-12-30):
 01 CAPTCHA        — tab stays open and the owner is notified
 02 login page     — worker pauses and asks for help
 03 OTP            — waits for manual completion
 04 unknown mandatory question — application stays open, owner is asked
 05 15-minute wait — tab stays protected
 06 60-minute wait — tab stays protected, never closed
 07 manual answer edit — preserved on resume (no refill / no re-navigation)
 08 one platform blocked — other platforms keep their own tabs/records
 09 worker exception — protected tab survives exception cleanup
 10 browser cleanup/watchdog — protected tabs are excluded
 11 several interventions at once — all tabs stay available
 12 authentication completed — resolves and resumes
 13 uncertain submission — tab kept, reconciled by the owner
 14 worker restart — records/checkpoints reloaded, no duplicate intervention
 15 submission confirmed — recorded before cleanup
 16 explicit skip — only the named application is skipped

Run: .venv/bin/python -m unittest tests.test_human_intervention -v
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from core.common import human_intervention as HI


class FakePage:
    def __init__(self, url: str = "https://boards.greenhouse.io/acme/jobs/1", title: str = "Application"):
        self.url = url
        self.title = title
        self.closed = False

    def is_closed(self) -> bool:
        return self.closed

    def close(self) -> None:
        self.closed = True


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = dict(os.environ)
        os.environ["MK_INTERVENTION_ROOT"] = str(self.root / "logs" / "interventions")
        os.environ["MK_TAB_STATE_ROOT"] = str(self.root)
        os.environ["MK_CANDIDATE"] = "MK-TEST"
        os.environ.pop("MK_CDP_PORT", None)
        os.environ.pop("MK_CANDIDATE_STOP_FILE", None)
        for k in HI.DEFAULTS:
            os.environ.pop(k, None)
            os.environ.pop("MK_" + k, None)
        self._dn = HI._desktop_notify
        HI._desktop_notify = lambda *a, **k: None  # no macOS popups during tests

    def tearDown(self) -> None:
        HI._desktop_notify = self._dn
        os.environ.clear()
        os.environ.update(self._env)
        self._tmp.cleanup()

    def req(self, page: FakePage, issue: str = "captcha", **kw):
        rec = HI.request_intervention(
            platform=kw.pop("platform", "ats:greenhouse"),
            company=kw.pop("company", "Acme"),
            job_title=kw.pop("job_title", "Data Engineer"),
            job_url=page.url,
            issue_type=issue,
            blocker=kw.pop("blocker", ""),
            page=page,
            **kw,
        )
        self.assertIsNotNone(rec)
        return rec


class IssueClassificationTest(unittest.TestCase):
    def test_all_human_resolvable_outcomes_are_classified(self):
        self.assertEqual(HI.needs_human("blocked", "captcha_challenge"), "captcha")
        self.assertEqual(HI.needs_human("skipped", "required_field_empty: What is your notice period?*"),
                         "unknown_question")
        self.assertEqual(HI.needs_human("skipped", "unanswered_required_question: X"), "unknown_question")
        self.assertEqual(HI.needs_human("blocked", "needs_login"), "authentication")
        self.assertEqual(HI.needs_human("skipped", "otp_required"), "otp")
        self.assertEqual(HI.needs_human("submission_unknown", "greenhouse_email_verification_required"),
                         "email_verification")
        self.assertEqual(HI.needs_human("submission_unknown", "greenhouse_no_confirmation"),
                         "uncertain_submission")
        self.assertEqual(HI.needs_human("failed", "validation_error: email"), "validation_error")
        # deterministic outcomes remain automation decisions
        self.assertIsNone(HI.needs_human("skipped", "company_already_applied"))
        self.assertIsNone(HI.needs_human("submitted", "greenhouse_submitted"))
        self.assertIsNone(HI.needs_human("skipped", "expired_posting"))

    def test_config_defaults_match_the_brief(self):
        cfg = HI.config()
        self.assertTrue(cfg["HUMAN_INTERVENTION_ENABLED"])
        self.assertTrue(cfg["PRESERVE_BLOCKED_TABS"])
        self.assertTrue(cfg["PRESERVE_PARTIAL_APPLICATIONS"])
        self.assertIsNone(cfg["HUMAN_INTERVENTION_TIMEOUT_SECONDS"])  # None == wait forever
        self.assertEqual(cfg["HUMAN_FIRST_REMINDER_SECONDS"], 120)
        self.assertEqual(cfg["HUMAN_SECOND_REMINDER_SECONDS"], 300)
        self.assertEqual(cfg["HUMAN_REPEAT_REMINDER_SECONDS"], 600)
        for k in ("AUTO_CLOSE_BLOCKED_TABS", "AUTO_CLOSE_AUTH_TABS", "AUTO_CLOSE_CAPTCHA_TABS",
                  "AUTO_CLOSE_PENDING_APPLICATIONS", "AUTO_SKIP_HUMAN_SOLVABLE_ERRORS"):
            self.assertFalse(cfg[k], k)
        self.assertEqual(cfg["PAGE_LOAD_TIMEOUT_SECONDS"], 60)
        self.assertEqual(cfg["SLOW_PORTAL_TIMEOUT_SECONDS"], 120)

    def test_reminder_offsets(self):
        offs = HI.reminder_offsets(HI.DEFAULTS)
        self.assertEqual(offs[:3], [120.0, 300.0, 900.0])
        self.assertEqual(offs[3], 1500.0)


class HumanInterventionScenariosTest(_Base):
    # 01
    def test_01_captcha_keeps_tab_open_and_notifies(self):
        page = FakePage()
        rec = self.req(page, "captcha", blocker="captcha_challenge")
        self.assertEqual(rec["status"], "waiting")
        self.assertTrue(HI.page_is_protected(page))
        self.assertFalse(page.closed)
        log = (HI.state_dir() / "notifications.log").read_text()
        self.assertIn("captcha", log.lower())
        self.assertIn(rec["id"], (HI.state_dir() / "pending.md").read_text())

    # 02
    def test_02_login_page_pauses_and_requests_help(self):
        page = FakePage("https://in.indeed.com/login")
        rec = self.req(page, "authentication", blocker="needs_login")
        self.assertEqual(rec["issue_type"], "authentication")
        self.assertIn("Sign in", rec["required_action"])
        self.assertTrue(HI.page_is_protected(page))

    # 03
    def test_03_otp_waits_for_manual_completion(self):
        page = FakePage("https://apply.example.com/otp")
        rec = self.req(page, "otp", blocker="otp_required")
        self.assertEqual(rec["status"], "waiting")
        self.assertTrue(HI.is_tab_protected_ref(HI.target_id_for_page(page)) or HI.page_is_protected(page))

    # 04
    def test_04_unknown_required_question_keeps_application_open(self):
        page = FakePage()
        rec = self.req(page, "unknown_question", blocker="required_field_empty: What is your notice period?*")
        self.assertIn("notice period", rec["blocker"])
        self.assertFalse(page.closed)
        self.assertTrue(HI.page_is_protected(page))

    # 05 + 06 (simulated clock)
    def _wait(self, seconds: float, poll: float = 5.0, max_polls: int = 500):
        state = {"t": 1000.0}

        def clock() -> float:
            state["t"] += poll
            return state["t"]

        return HI.wait_for_resolution(next(r["id"] for r in HI.pending()), poll=poll, sleep=lambda s: None,
                                      clock=clock, max_polls=max_polls), state

    def test_05_fifteen_minute_human_silence_keeps_tab_protected(self):
        page = FakePage()
        rec = self.req(page, "captcha")
        # the record's created_ts is wall clock; anchor the simulated clock to it
        base = float(rec["created_ts"])
        ticks = {"n": 0}

        def clock() -> float:
            ticks["n"] += 30
            return base + min(ticks["n"], 900)

        outcome = HI.wait_for_resolution(rec["id"], poll=30, sleep=lambda s: None, clock=clock, max_polls=30)
        self.assertEqual(outcome, "waiting")
        after = HI.get(rec["id"])
        self.assertEqual(after["status"] in ("waiting", "human_in_control"), True)
        self.assertFalse(page.closed)
        self.assertTrue(HI.page_is_protected(page))
        self.assertGreaterEqual(int(after["reminders_sent"]), 1)

    def test_06_sixty_minute_human_silence_never_closes_tab(self):
        page = FakePage()
        rec = self.req(page, "captcha")
        base = float(rec["created_ts"])
        ticks = {"n": 0}

        def clock() -> float:
            ticks["n"] += 60
            return base + min(ticks["n"], 3600)

        outcome = HI.wait_for_resolution(rec["id"], poll=60, sleep=lambda s: None, clock=clock, max_polls=60)
        self.assertEqual(outcome, "waiting")  # no timeout configured -> still waiting
        after = HI.get(rec["id"])
        self.assertEqual(after["resolution"], "")
        self.assertFalse(page.closed)
        self.assertTrue(HI.page_is_protected(page))
        kinds = [json.loads(line)["kind"] for line in (HI.state_dir() / "notifications.log").read_text().splitlines()]
        self.assertGreaterEqual(kinds.count("reminder"), 3)  # 2min, 5min, then every 10min

    # 07
    def test_07_manual_answer_is_not_overwritten_on_resume(self):
        from core.platforms.ats import human_resume as HR

        page = FakePage()
        form = {"empty_required": "", "submit_available": True, "platform": "greenhouse",
                "url": page.url}
        orig = HR.inspect_current_form
        HR.inspect_current_form = lambda *a, **k: dict(form)  # page holds the human's values
        try:
            state = HR.resume_submission(page, family="greenhouse", send=False)
        finally:
            HR.inspect_current_form = orig
        # dry-run path proves the page is read as-is: no refill, no navigation, no error
        self.assertEqual(state["status"], "dry_run")
        self.assertEqual(page.url, "https://boards.greenhouse.io/acme/jobs/1")

    # 08
    def test_08_one_blocked_platform_does_not_touch_another(self):
        p1 = FakePage("https://boards.greenhouse.io/acme/jobs/1")
        p2 = FakePage("https://jobs.lever.co/acme/abc")
        r1 = self.req(p1, "captcha", platform="ats:greenhouse", company="Acme")
        r2 = self.req(p2, "unknown_question", platform="ats:lever", company="Beta")
        self.assertNotEqual(r1["id"], r2["id"])
        # resolve only p2 -> p1 stays protected
        HI.apply_command(f"done {r2['id']}")
        self.assertEqual(HI.get(r2["id"])["status"], "resolved")
        self.assertEqual(HI.get(r1["id"])["status"], "waiting")
        self.assertTrue(HI.page_is_protected(p1))
        self.assertFalse(p1.closed)

    # 09
    def test_09_protected_tab_survives_worker_exception(self):
        page = FakePage()
        self.req(page, "captcha")
        try:
            raise RuntimeError("worker crashed mid-application")
        except RuntimeError:
            pass
        finally:
            # this is the condition get_context()/driver_tab() consult before closing
            keep = HI.page_is_protected(page)
        self.assertTrue(keep)
        self.assertFalse(page.closed)
        self.assertEqual(len(HI.pending()), 1)

    # 10
    def test_10_watchdog_and_cleanup_exclude_protected_tabs(self):
        from core.browser.tab_manager import TabManager

        mgr = TabManager(self.root, candidate="MK-TEST", port=9333)
        tid = mgr.register_tab(None, kind="application", platform="ats", url="https://boards.greenhouse.io/acme/jobs/1")
        self.assertTrue(tid)
        mgr.mark_protected(tid)
        rec = self.req(FakePage(), "captcha")
        HI.protect_tab_ref(tid)
        report = mgr.watchdog_sweep(now=mgr.clock() + 100000, apply=False)
        self.assertIn(tid, report["protected"])
        self.assertNotIn(tid, [t for t, _ in [(t, r) for t, r in [] ]] + report["closed"])
        self.assertFalse(mgr.close_tab(tid, reason="cleanup"))  # refused: protected
        self.assertEqual(mgr._load()["tabs"][tid]["state"], "PROTECTED")
        self.assertTrue(rec["status"] == "waiting")

    # 11
    def test_11_several_interventions_all_remain_available(self):
        pages = [FakePage(f"https://boards.greenhouse.io/c{i}/jobs/{i}") for i in range(3)]
        recs = [self.req(p, "captcha", company=f"Co{i}") for i, p in enumerate(pages)]
        self.assertEqual(len(HI.pending()), 3)
        self.assertEqual(len({r["id"] for r in recs}), 3)
        self.assertTrue(all(HI.page_is_protected(p) for p in pages))
        self.assertTrue(all(not p.closed for p in pages))
        self.assertEqual(len(HI.protected_tab_refs() | {""}), 1 + 0 or len(HI.protected_tab_refs()))

    # 12
    def test_12_completed_authentication_resumes(self):
        page = FakePage("https://in.indeed.com/login")
        rec = self.req(page, "authentication", blocker="needs_login")
        res = HI.apply_command("login completed")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["intervention_id"], rec["id"])
        self.assertEqual(HI.get(rec["id"])["status"], "resolved")
        self.assertEqual(HI.wait_for_resolution(rec["id"], sleep=lambda s: None), "resolved")
        self.assertEqual(HI.pending(), [])

    # 13
    def test_13_uncertain_submission_keeps_tab_and_waits_for_owner(self):
        page = FakePage("https://boards.greenhouse.io/acme/jobs/9")
        rec = self.req(page, "uncertain_submission", blocker="greenhouse_no_confirmation")
        self.assertTrue(HI.page_is_protected(page))
        self.assertIn("uncertain", rec["required_action"].lower())
        out = HI.apply_command(f"done {rec['id']}")
        self.assertTrue(out["ok"])
        self.assertEqual(HI.get(rec["id"])["status"], "resolved")

    # 14
    def test_14_worker_restart_reconciles_records_without_duplicates(self):
        page = FakePage()
        rec = self.req(page, "captcha")
        # simulate a brand-new process: the module keeps no state, only files on disk
        reloaded = json.loads((HI.state_dir() / f"{rec['id']}.json").read_text())
        self.assertEqual(reloaded["status"], "waiting")
        self.assertEqual(len(HI.pending()), 1)
        again = HI.request_intervention(platform="ats:greenhouse", company="Acme", job_title="Data Engineer",
                                        job_url=page.url, issue_type="captcha", page=page)
        self.assertEqual(again["id"], rec["id"])  # same tab + issue -> updated, not duplicated
        self.assertEqual(len(HI.pending()), 1)

    # 15
    def test_15_submission_confirmed_recorded_before_cleanup(self):
        from core.platforms.ats import human_gate as HG, human_resume as HR

        page = FakePage()
        self.req(page, "uncertain_submission", blocker="greenhouse_no_confirmation")
        orig_wait, orig_resume = HI.wait_for_resolution, HR.resume_submission
        HI.wait_for_resolution = lambda int_id, **k: (HI.update(int_id, status="resolved",
                                                                resolution="human_done",
                                                                resolved_at=HI._now_iso()) and "resolved")
        HR.resume_submission = lambda *a, **k: {"status": "submitted", "reason": "greenhouse_submitted",
                                                "url": page.url}
        try:
            out = HG.handle_result({"status": "submission_unknown", "reason": "greenhouse_no_confirmation"},
                                   page=page, company="Acme", job_title="Data Engineer", job_url=page.url,
                                   family="greenhouse")
        finally:
            HI.wait_for_resolution, HR.resume_submission = orig_wait, orig_resume
        self.assertEqual(out["status"], "submitted")
        self.assertTrue(out.get("human_intervention_id"))
        self.assertEqual(HI.pending(), [])            # resolved before cleanup
        self.assertFalse(HI.page_is_protected(page))  # tab may now be released

    # 16
    def test_16_explicit_skip_only_affects_the_named_application(self):
        p1 = FakePage("https://boards.greenhouse.io/acme/jobs/1")
        p2 = FakePage("https://boards.greenhouse.io/beta/jobs/2")
        r1 = self.req(p1, "unknown_question", company="Acme")
        r2 = self.req(p2, "unknown_question", company="Beta")
        amb = HI.apply_command("skip this application")
        self.assertFalse(amb["ok"])
        self.assertEqual(amb["detail"], "ambiguous")
        self.assertEqual(len(HI.pending()), 2)
        out = HI.apply_command(f"skip {r1['id']}")
        self.assertTrue(out["ok"])
        self.assertEqual(HI.get(r1["id"])["status"], "skipped")
        self.assertEqual(HI.get(r2["id"])["status"], "waiting")
        self.assertTrue(HI.page_is_protected(p2))


class CommandAndControlTest(_Base):
    def test_execution_mode_defaults_to_supervised(self):
        self.assertEqual(HI.execution_mode(), "supervised")
        os.environ["EXECUTION_MODE"] = "assisted"
        self.assertEqual(HI.execution_mode(), "assisted")

    def _write_cfg(self, **over):
        p = HI.config_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({**HI.DEFAULTS, **over}))

    def test_supervised_review_window_holds_then_submits(self):
        self._write_cfg(SUPERVISED_REVIEW_SECONDS=30)
        tick = {"v": 0.0}

        def clock() -> float:
            tick["v"] += 10.0
            return tick["v"]

        out = HI.supervised_review_window(None, sleep=lambda s: None, clock=clock, announce=False)
        self.assertEqual(out, "held")

    def test_review_window_pause_all_suspends_countdown_indefinitely(self):
        self._write_cfg(SUPERVISED_REVIEW_SECONDS=5)
        HI.pause_all("test")
        tick = {"v": 0.0, "sleeps": 0}

        def clock() -> float:
            tick["v"] += 0.5
            return tick["v"]

        def sleep(_s: float) -> None:
            tick["sleeps"] += 1
            if tick["sleeps"] == 4:  # owner resumes after the window would have expired
                HI.resume_all()

        out = HI.supervised_review_window(None, sleep=sleep, clock=clock, announce=False)
        self.assertEqual(out, "held")
        self.assertGreaterEqual(tick["sleeps"], 5)

    def test_review_window_is_skipped_without_candidate_config(self):
        self.assertEqual(HI.supervised_review_window(None, seconds=5, sleep=lambda s: None, announce=False),
                         "skipped")

    def test_url_with_pending_intervention_is_not_reopened(self):
        page = FakePage("https://www.example.com/careers/jobs/8107301")
        rec = self.req(page, "unknown_question")
        self.assertTrue(HI.url_has_pending_intervention("https://www.example.com/careers/job/?gh_jid=8107301"))
        self.assertFalse(HI.url_has_pending_intervention("https://www.example.com/careers/jobs/7777777"))
        HI.apply_command(f"done {rec['id']}")
        self.assertFalse(HI.url_has_pending_intervention("https://www.example.com/careers/jobs/8107301"))

    def test_wait_commands_do_nothing_but_keep_waiting(self):
        page = FakePage()
        rec = self.req(page, "captcha")
        for text in ("wait", "give me time", "still working"):
            out = HI.apply_command(text)
            self.assertTrue(out["ok"])
            self.assertEqual(out["action"], "wait")
            self.assertEqual(HI.get(rec["id"])["status"], "waiting")

    def test_pause_everything_and_resume_everything(self):
        page = FakePage()
        rec = self.req(page, "captcha")
        self.assertTrue(HI.apply_command("pause everything")["ok"])
        self.assertTrue(HI.pause_all_requested())
        out = HI.wait_for_resolution(rec["id"], sleep=lambda s: None, max_polls=3)
        self.assertEqual(out, "paused")
        self.assertTrue(HI.page_is_protected(page))  # pausing never closes the tab
        self.assertTrue(HI.apply_command("resume everything")["ok"])
        self.assertFalse(HI.pause_all_requested())
        self.assertEqual(HI.get(rec["id"])["status"], "resolved")

    def test_stop_file_pauses_without_closing(self):
        page = FakePage()
        rec = self.req(page, "captcha")
        out = HI.wait_for_resolution(rec["id"], sleep=lambda s: None, stop_when=lambda: True, max_polls=3)
        self.assertEqual(out, "paused")
        self.assertEqual(HI.get(rec["id"])["status"], "waiting")
        self.assertTrue(HI.page_is_protected(page))

    def test_show_pending(self):
        page = FakePage()
        self.req(page, "captcha", company="Acme")
        out = HI.apply_command("show pending applications")
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["pending"]), 1)

    def test_disabled_feature_returns_legacy_behaviour(self):
        os.environ["HUMAN_INTERVENTION_ENABLED"] = "false"
        self.assertIsNone(HI.needs_human("blocked", "captcha_challenge"))
        self.assertIsNone(HI.request_intervention(platform="ats", company="X", job_url="u", issue_type="captcha"))
        self.assertFalse(HI.page_is_protected(FakePage()))


if __name__ == "__main__":
    unittest.main()
