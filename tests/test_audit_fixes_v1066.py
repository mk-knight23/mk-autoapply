"""Regression tests for repository-wide minute bugs resolved in v1.0.66."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.candidates.discovery_store import _matches_role_term
from core.common import company_guard as cg
from core.common import failure_taxonomy as ft
from core.common import form_filler as ff
from core.direct import generic as dg
from core.forms.classifier import classify_field
from core.platforms.aggregator.driver import normalise
from core.platforms.ats import human_gate as hg
from core.profile.payload import _is_legacy_owner, build_payload
from core.verification import reservations as rsv


class AuditFixesV1066Tests(unittest.TestCase):
    def test_legacy_owner_respects_is_owner_when_resumes_dir_injected(self) -> None:
        prof = {"candidateId": "MK-0001", "isOwner": True, "resumesDir": "/tmp/resumes", "willingToRelocate": False}
        self.assertTrue(_is_legacy_owner(prof))
        payload = build_payload(prof, {})
        self.assertEqual(payload["country"], "India")
        self.assertFalse(payload["relocate_ok"])

    def test_gh_src_not_treated_as_requisition_id_and_view_job_not_company_slug(self) -> None:
        toks = cg.requisition_tokens("https://boards.greenhouse.io/acme/jobs/123456?gh_src=Indeed")
        self.assertNotIn("req:indeed", toks)
        self.assertEqual(cg.company_identifiers("", "https://my.greenhouse.io/view_job?job_id=1"), set())
        self.assertEqual(cg.company_identifiers("", "https://apply.workable.com/j/ABC123"), set())

    def test_option_matches_no_never_matches_yes_i_require_sponsorship(self) -> None:
        self.assertFalse(ff._option_matches("Yes, I require sponsorship", "no"))
        self.assertTrue(ff._option_matches("No, I do not require sponsorship", "no"))

    def test_blocked_not_misclassified_as_ambiguous_submission(self) -> None:
        cause = ft.classify_outcome("blocked", "captcha_wall")
        self.assertNotEqual(cause.code, "ambiguous_submission")

    def test_reservations_allow_duplicate_and_expired_from_active_states(self) -> None:
        self.assertIn(rsv.DUPLICATE, rsv._ALLOWED[rsv.RESERVED])
        self.assertIn(rsv.DUPLICATE, rsv._ALLOWED[rsv.FORM_OPENED])
        self.assertIn(rsv.EXPIRED, rsv._ALLOWED[rsv.FORM_COMPLETED])

    def test_semantic_classifier_handles_snake_camel_and_date_labels(self) -> None:
        self.assertEqual(classify_field({"html_id": "email_address", "field_type": "text"}).canonical_key, "email")
        self.assertEqual(classify_field({"name_attr": "phoneNumber", "field_type": "text"}).canonical_key, "phone")
        self.assertEqual(classify_field({"label": "LinkedIn URL", "field_type": "url"}).canonical_key, "linkedin")

    def test_discovery_store_keeps_ai_ml_tokens(self) -> None:
        self.assertFalse(_matches_role_term("mechanical engineer", "AI Engineer"))
        self.assertTrue(_matches_role_term("senior ai engineer", "AI Engineer"))
        self.assertFalse(_matches_role_term("pastry chef", "AI ML"))

    def test_aggregator_normalise_preserves_query_job_ids(self) -> None:
        a = normalise("simplyhired", {"title": "AI", "url": "https://www.simplyhired.com/viewjob?jk=abc111"}, "US")
        b = normalise("simplyhired", {"title": "ML", "url": "https://www.simplyhired.com/viewjob?jk=xyz222"}, "US")
        self.assertNotEqual(a["job_id"], b["job_id"])
        self.assertTrue(a["job_id"].endswith("abc111"))

    def test_direct_generic_submit_selectors_exclude_entry_ctas(self) -> None:
        joined = "\n".join(dg._SUBMIT_SELECTORS).lower()
        self.assertNotIn("apply now", joined)
        self.assertNotIn("apply for this job", joined)

    def test_human_gate_resolved_uncertain_submission_does_not_resubmit(self) -> None:
        res = {"status": "submission_unknown", "reason": "greenhouse_no_confirmation", "url": "https://example.com/job"}
        with patch.dict("os.environ", {"MK_NONBLOCKING_INTERVENTION": "0"}), \
             patch("core.common.human_intervention.request_intervention", return_value={"id": "INT-1"}), \
             patch("core.common.human_intervention.wait_for_resolution", return_value="resolved"), \
             patch("core.common.human_intervention.get", return_value={"id": "INT-1", "resolution": "confirmed"}), \
             patch("core.platforms.ats.human_resume.resume_submission") as mock_resume:
            out = hg.handle_result(
                res,
                page=object(),
                company="Acme",
                job_title="AI",
                job_url="https://example.com/job",
                family="greenhouse",
            )
        mock_resume.assert_not_called()
        self.assertEqual(out["status"], "submitted")
        self.assertEqual(out["human_intervention_id"], "INT-1")

    def test_human_intervention_command_word_boundaries_and_issue_priority(self) -> None:
        from core.common import human_intervention as HI

        self.assertEqual(
            HI.needs_human("skipped", "unanswered_required_question: Describe a technical challenge*"),
            "unknown_question",
        )
        fake_pending = [{"id": "INT-9", "platform": "ats:greenhouse", "company": "Close.io", "job_title": "AI", "tab_ref": ""}]
        with patch.object(HI, "pending", return_value=fake_pending), \
             patch.object(HI, "update", return_value=fake_pending[0]):
            out = HI.apply_command("done Close.io")
        self.assertTrue(out["ok"])
        self.assertEqual(out["action"], "resume")

    def test_resolver_cache_requires_listing_title_and_rate_limits_candidate_scoped(self) -> None:
        from core.direct import resolver as dr
        from core.common import logger as lg
        import tempfile

        fake_cache = {"acme": {"job_url": "https://jobs.lever.co/acme/123", "listing_title": "Sales Intern"}}
        class _FakeCache:
            def get(self, co):
                return fake_cache.get(co.lower())
        res = dr.resolve_career_target({"title": "Principal AI Engineer", "company": "Acme"}, cache=_FakeCache())
        self.assertEqual(res.get("method"), "none")

        with tempfile.TemporaryDirectory() as td:
            csv_p = Path(td) / "candidates" / "MK-0002" / "applications.csv"
            csv_p.parent.mkdir(parents=True)
            lg.log_application(platform="wellfound", job_id="1", title="AI", company="X", url="https://x", status="skipped", reason="account_cap", csv_path=str(csv_p))
            self.assertTrue((csv_p.parent / "logs" / "platform_limits.json").is_file())

    def test_bamboohr_endash_select_placeholder_skipped_and_iframe_element_ignored(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from core.forms import assist

        self.assertEqual(
            ff._fallback_option_text(["–Select–", "--Select--", "No"], "Have you previously worked here?", {}),
            "No",
        )
        fake_snap = SimpleNamespace(valid=True, elements=[SimpleNamespace(visible=True, enabled=True, tag="input")])
        iframe_field = MagicMock()
        iframe_field.evaluate.side_effect = [0, False, "input"]
        self.assertIsNone(assist.element_for(fake_snap, iframe_field))

    def test_smartrecruiters_cancel_uses_js_click_not_blocking_wrapper_click(self) -> None:
        src = Path(ROOT / "core/platforms/ats/smartrecruiters.py").read_text(encoding="utf-8")
        self.assertNotIn("cb.click()", src)
        self.assertIn('inner.evaluate("el => el.click()")', src)

    def test_pending_url_matcher_reads_disk_once_and_dead_pid_tabs_release_admit(self) -> None:
        import tempfile
        from core.browser.tab_manager import TabLimits, TabManager
        from core.common import human_intervention as HI

        with patch.object(HI, "pending", return_value=[{"job_url": "https://boards.greenhouse.io/acme/jobs/1234567?gh_src=x"}]) as mock_pend:
            matcher = HI.pending_url_matcher()
            self.assertTrue(matcher("https://boards.greenhouse.io/acme/jobs/1234567"))
            self.assertTrue(matcher("https://acme.com/apply?gh_jid=1234567"))
            self.assertFalse(matcher("https://boards.greenhouse.io/acme/jobs/9999999"))
        self.assertEqual(mock_pend.call_count, 1)

        with tempfile.TemporaryDirectory() as td:
            mgr = TabManager(td, candidate="MK-0001", limits=TabLimits(max_global_managed_tabs=1, max_application_tabs_per_candidate=1))
            mgr._mutate(lambda d: d["tabs"].update({"dead-tab": {"state": "ACTIVE", "purpose": "application", "candidate": "MK-0001", "owner": "w:1", "owner_pid": 2_000_000_000}}) or True)
            ok, reason = mgr.admit_new_tab("application")
            self.assertTrue(ok, reason)

    def test_v1072_recruitee_send_selector_and_verified_qa_rules(self) -> None:
        self.assertIn('button:text-is("Send")', dg._SUBMIT_SELECTORS)
        prof = {"candidateId": "MK-0001", "country": "India", "city": "Pune", "state": "Maharashtra"}
        self.assertEqual(ff.resolve_field_answer("Do you have working experience with AWS, GCP, or other major public clouds?*", {}, prof), "Yes")
        self.assertEqual(ff.resolve_field_answer("Do you hold any other offers?*", {}, prof), "No")
        self.assertEqual(ff.resolve_field_answer("Do you have native-level or JLPT N1-level proficiency in Japanese conversation, reading, and writing?*", {}, prof), "No")
        self.assertEqual(ff.resolve_field_answer("What location do you intend to work out of?*", {}, prof), "Pune, Maharashtra, India")

    def test_v1073_state_select_cloud_hardest_and_direct_terminal_completion(self) -> None:
        from types import SimpleNamespace
        from core.common import outcome_log
        from core.platforms.wellfound import driver as wf

        prof = {"candidateId": "MK-0001", "country": "India", "city": "Pune", "state": "Maharashtra"}
        self.assertEqual(ff.resolve_field_answer("State\nSelect a state", {}, prof), "Outside US (India)")
        self.assertEqual(ff.resolve_field_answer("Years of experience GCP/AWS/ or Azure? *", {}, prof), "2")
        self.assertIn("Azure", ff.resolve_field_answer("Which cloud AI platforms have you used hands-on?*", {}, prof) or "")
        self.assertIsNotNone(ff.essay_fallback("What is the hardest thing you have built?", company="Powerprozesse", job_title="AI Engineer", profile=prof))

        missing: list[str] = []
        ok, _ = wf.answer_questions(
            [{"id": "q1", "question": "Pick track", "required": True, "kind": "select", "options": [{"id": "o1", "label": "Frontend"}]}],
            answer_bank={"Pick track": "UnknownTrackOption"},
            answers_path=None,
            missing_out=missing,
        )
        self.assertFalse(ok)
        self.assertEqual(missing, ["Pick track"])

        marked: list[tuple[str, str]] = []
        state = SimpleNamespace(mark_completed=lambda p, j: marked.append((p, j)))
        throttle = SimpleNamespace(record_apply=lambda: None)
        outcome_log.record_direct_result(
            {"status": "skipped", "reason": "no_submit_button", "ats": "custom"},
            platform="wellfound", job_id="wf-123", title="AI", company="Co",
            listing_url="https://wellfound.com/jobs/123", target_url="https://co.example/job",
            csv_path="/tmp/nonexistent_v1073.csv", counts={}, state=state, throttle=throttle,
            log_application=lambda **kw: None,
        )
        self.assertEqual(marked, [("wellfound", "wf-123")])
        # Verify ats_family_worker accepts secondary and specialized ATS families
        self.assertIn("secondary", Path(ROOT / "scripts/ops/ats_family_worker.py").read_text(encoding="utf-8"))

    def test_v1074_phantom_protected_reaping_and_pay_government_qa(self) -> None:
        import tempfile
        from core.browser.tab_manager import TabLimits, TabManager
        from core.common.answers import lookup

        with tempfile.TemporaryDirectory() as td:
            mgr = TabManager(td, candidate="MK-0001", limits=TabLimits(max_global_managed_tabs=1, max_application_tabs_per_candidate=1))
            mgr._mutate(lambda d: d["tabs"].update({
                "ghost-blank": {"state": "PROTECTED", "purpose": "application", "candidate": "MK-0001", "url": "about:blank", "owner_pid": 2_000_000_000, "protected": True},
                "ghost-rsv": {"state": "RESERVED", "purpose": "application", "candidate": "MK-0001", "url": "", "owner_pid": 2_000_000_000},
            }) or True)
            ok, reason = mgr.admit_new_tab("application")
            self.assertTrue(ok, reason)
            tabs_after = mgr._load()["tabs"]
            self.assertEqual(tabs_after["ghost-blank"]["state"], "CLOSED")
            self.assertEqual(tabs_after["ghost-rsv"]["state"], "CLOSED")
            # Live real-URL protected tab must remain protected
            mgr._mutate(lambda d: d["tabs"].update({
                "real-hitl": {"state": "PROTECTED", "purpose": "application", "candidate": "MK-0001", "url": "https://jobs.ashbyhq.com/acme/1", "owner_pid": 2_000_000_000, "protected": True},
            }) or True)
            ok2, _ = mgr.admit_new_tab("application")
            self.assertTrue(ok2)
            self.assertEqual(mgr._load()["tabs"]["real-hitl"]["state"], "PROTECTED")

        prof = {"candidateId": "MK-0001", "country": "India"}
        self.assertEqual(lookup("Desired Annual Pay (in USD) *", {"Desired Salary": "120000"}), "120000")
        self.assertEqual(ff.resolve_field_answer("What is your current location (State)?*", {}, prof), "Outside US (India)")
        self.assertEqual(ff.resolve_field_answer("Are you currently restricted from communicating with, lobbying, or working on contracts involving any specific government agency or official?*", {}, prof), "No")
        self.assertEqual(ff.resolve_field_answer("Are you a close relative of a government official?", {}, prof), "No")

    def test_v1075_conflict_school_and_language_proficient_qa(self) -> None:
        from core.common.answers import lookup

        prof = {"candidateId": "MK-0001", "country": "India"}
        self.assertEqual(
            ff.resolve_field_answer(
                "Do you currently hold any outside employment, board seats, consulting roles, or financial interests that could create a conflict of interest with Legion?*",
                {},
                prof,
            ),
            "No",
        )
        self.assertEqual(ff.resolve_field_answer("Please select all the languages you are proficient in", {}, prof), "English")
        self.assertEqual(
            lookup("Please select your college or University: *", {"School": "M.S. Bidve Engineering College, Latur"}),
            "M.S. Bidve Engineering College, Latur",
        )

    def test_v1076_enforce_cdp_tab_cap_closes_excess_and_debarred_qa(self) -> None:
        import os
        import tempfile
        from core.browser.tab_manager import TabLimits, TabManager

        with tempfile.TemporaryDirectory() as td:
            mgr = TabManager(
                td,
                candidate="MK-0001",
                port=9222,
                limits=TabLimits(max_global_managed_tabs=4, max_application_tabs_per_candidate=2),
            )
            now = mgr.clock()
            # 1 live active tab, 6 protected tabs, 2 extra blanks, 2 duplicate login tabs = 11 open CDP targets
            targets = [
                {"id": "live-act", "type": "page", "url": "https://jobs.ashbyhq.com/cohere/1"},
                {"id": "auth-1", "type": "page", "url": "https://secure.indeed.com/auth"},
                {"id": "auth-2", "type": "page", "url": "https://secure.indeed.com/auth"},
                {"id": "blank-1", "type": "page", "url": "about:blank"},
                {"id": "blank-2", "type": "page", "url": "about:blank"},
            ] + [
                {"id": f"prot-{i}", "type": "page", "url": f"https://boards.greenhouse.io/acme/jobs/{i}"}
                for i in range(6)
            ]
            mgr._mutate(lambda d: d["tabs"].update({
                "t-live": {"state": "ACTIVE", "purpose": "application", "candidate": "MK-0001", "url": "https://jobs.ashbyhq.com/cohere/1", "target_id": "live-act", "owner_pid": os.getpid(), "heartbeat_at": now, "created_at": now},
                **{
                    f"t-prot-{i}": {"state": "PROTECTED", "protected": True, "purpose": "application", "candidate": "MK-0001", "url": f"https://boards.greenhouse.io/acme/jobs/{i}", "target_id": f"prot-{i}", "owner_pid": os.getpid(), "last_activity_at": now - (100 - i), "created_at": now - (100 - i)}
                    for i in range(6)
                },
            }) or True)
            closed_targets: list[str] = []
            rep = mgr.enforce_cdp_tab_cap(
                max_open_tabs=6,
                max_protected_tabs=3,
                targets=targets,
                close_target_fn=lambda _p, tid: closed_targets.append(tid) or True,
            )
            self.assertIn("auth-2", closed_targets)
            self.assertIn("blank-2", closed_targets)
            self.assertNotIn("live-act", closed_targets)
            self.assertNotIn("auth-1", closed_targets)
            self.assertLessEqual(rep["open_after"], 6)
            # Oldest protected tabs closed while newest protected tabs survive
            self.assertIn("prot-0", closed_targets)
            self.assertNotIn("prot-5", closed_targets)

        prof = {"candidateId": "MK-0001", "country": "India"}
        self.assertEqual(
            ff.resolve_field_answer(
                "Have you ever been debarred, suspended, or declared ineligible from participating in government contracts or regulated industry activities?*",
                {},
                prof,
            ),
            "No",
        )


if __name__ == "__main__":
    unittest.main()
