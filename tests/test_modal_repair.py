"""Regression tests for the v1.0.12 modal repairs.

Covers two production blockers observed on 2026-12-17:

* Wellfound: the whole queue was burned against a DataDome "Security Check" 403 page, and
  the "maximum number of active applications" account cap was logged as a generic failure.
* ZipRecruiter: required start-date screening questions are date pickers fed "Immediately"
  (blocking Continue), and a pre-filled Email Address holding a location string was skipped.
"""

from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from core.platforms.wellfound import apply_to_job as wf_apply_to_job
from core.platforms.wellfound.driver import is_security_check_body
from core.platforms.wellfound.graphql import GraphQLHTTPError, GraphQLQueryError
from core.platforms.ziprecruiter.driver import zr_date_candidates, zr_date_question_kind, zr_seed_matches_answer
from core.common.answers import lookup
from core.common.form_filler import resolve_field_answer

_SECURITY_CHECK_HTML = (
    '<!DOCTYPE html>\n<html lang="en"><head><meta charset="UTF-8" />'
    "<title>Security Check | Wellfound</title></head><body>Verify you are human</body></html>"
)
_GRAPHQL_JSON = '{"data":{"jobListing":{"id":"1"}}}'


def _modal_stub() -> dict:
    return {
        "startup_id": "42",
        "startup_name": "Acme AI",
        "title": "AI Engineer",
        "offsite_url": None,
        "already_applied": False,
        "candidate_note_required": False,
        "ai_assessment_required": False,
        "qualification_errors": [],
        "questions": [],
        "question_sets": [],
    }


class TestWellfoundSecurityCheck(unittest.TestCase):
    def test_security_check_body_detected(self) -> None:
        self.assertTrue(is_security_check_body(_SECURITY_CHECK_HTML))
        self.assertFalse(is_security_check_body(_GRAPHQL_JSON))
        self.assertFalse(is_security_check_body(""))

    def test_403_security_check_returns_blocked_instead_of_failed(self) -> None:
        err = GraphQLHTTPError("JobApplicationModal", 403, _SECURITY_CHECK_HTML)
        with patch("core.platforms.wellfound.driver.get_application_modal", side_effect=err):
            res = wf_apply_to_job(page=None, job_id="123", answer_bank={}, send=True)
        self.assertEqual(res["status"], "blocked")
        self.assertIn("security_check", res["reason"])

    def test_plain_403_is_still_a_failure(self) -> None:
        err = GraphQLHTTPError("JobApplicationModal", 403, "Forbidden")
        with patch("core.platforms.wellfound.driver.get_application_modal", side_effect=err):
            res = wf_apply_to_job(page=None, job_id="123", answer_bank={}, send=True)
        self.assertEqual(res["status"], "failed")

    def test_active_application_cap_returns_cap_status(self) -> None:
        err = GraphQLQueryError(
            "CreateJobApplication",
            [{"message": "Sorry, you've reached the maximum number of active applications."}],
        )
        with patch("core.platforms.wellfound.driver.get_application_modal", return_value=_modal_stub()), \
                patch("core.platforms.wellfound.driver.company_guard_reason", return_value=None), \
                patch("core.platforms.wellfound.driver.submit_application", side_effect=err):
            res = wf_apply_to_job(page=None, job_id="123", answer_bank={}, send=True)
        self.assertEqual(res["status"], "cap")
        self.assertIn("maximum number of active applications", res["reason"])


class TestZipRecruiterDateAndSeed(unittest.TestCase):
    def test_start_date_questions_are_recognised(self) -> None:
        self.assertEqual(zr_date_question_kind("available_start_date", "When can you start?"), "start")
        self.assertEqual(zr_date_question_kind("date_available", "Date Available"), "start")
        self.assertEqual(zr_date_question_kind("startDate", "Earliest start date?"), "start")
        self.assertEqual(zr_date_question_kind("", "On what date would you be available for work?"), "start")
        self.assertEqual(zr_date_question_kind("date10", "Today's Date"), "today")
        # Education start-year fields must stay plain numeric answers (2018).
        self.assertEqual(zr_date_question_kind("start_year", "Start date year"), "")
        self.assertEqual(zr_date_question_kind("", "What is your desired salary?"), "")

    def test_start_date_answer_is_today_not_immediately(self) -> None:
        cands = zr_date_candidates(date(2026, 12, 17))
        self.assertEqual(cands[0], "12/17/2026")
        self.assertIn("2026-12-17", cands)

    def test_seed_match(self) -> None:
        self.assertTrue(zr_seed_matches_answer("Kazi", "Kazi"))
        self.assertTrue(zr_seed_matches_answer("Pune, Maharashtra, India", "Pune"))
        self.assertFalse(zr_seed_matches_answer("Pune, Maharashtra, India", "kazimusharraf1234@gmail.com"))


class TestAnswerRules(unittest.TestCase):
    _BANK = {"Are you legally authorized to work in India?": "Yes"}

    def test_residence_scoped_authorization_is_yes(self) -> None:
        q = "In the country you reside in, are you currently authorized to work there?*"
        self.assertEqual(resolve_field_answer(q, self._BANK, {"country": "India"}), "Yes")

    def test_us_authorization_stays_no(self) -> None:
        q = "Are you authorized to work in the United States?*"
        self.assertEqual(resolve_field_answer(q, self._BANK, {"country": "India"}), "No")

    def test_current_employer_question_is_no_for_other_companies(self) -> None:
        self.assertEqual(resolve_field_answer("Do you currently work at Auvik?*", {}, {}), "No")

    def test_current_employer_question_is_yes_for_own_company(self) -> None:
        q = "Do you currently work for Independent AI & Digital Solutions?"
        self.assertEqual(resolve_field_answer(q, {}, {}), "Yes")


class TestFuzzyTopicGuard(unittest.TestCase):
    def test_email_address_never_fuzzy_matches_mailing_address(self) -> None:
        bank = {"Mailing Address": "Pune, Maharashtra, India", "Address": "Pune, Maharashtra, India"}
        self.assertIsNone(lookup("Email Address", bank))
        self.assertEqual(lookup("Mailing Address", bank), "Pune, Maharashtra, India")

    def test_email_address_resolves_to_profile_email(self) -> None:
        bank = {"Mailing Address": "Pune, Maharashtra, India"}
        profile = {"email": "candidate@example.com"}
        self.assertEqual(resolve_field_answer("Email Address", bank, profile), "candidate@example.com")

    def test_right_to_work_in_us_statement_resolves_to_us_auth_answer(self) -> None:
        bank = {
            "Are you authorized to work in the US?": "No",
            "Are you currently located in the US?": "No",
        }
        q = "Which of the following statements best describes your right to work in the United States?*"
        self.assertEqual(lookup(q, bank), "No")
        q2 = "This role requires residence in the United States. Do you currently reside in the U.S.?*"
        self.assertEqual(lookup(q2, bank), "No")


class TestComboboxOptionAndPhoneCountryMatching(unittest.TestCase):
    def test_option_matches_phone_country_with_or_without_dial_code(self) -> None:
        from core.common.form_filler import _option_matches

        self.assertTrue(_option_matches("united states", "united states (+1)"))
        self.assertTrue(_option_matches("united states (+1)", "united states"))
        self.assertFalse(_option_matches("united kingdom (+44)", "united states (+1)"))

    def test_zr_combobox_selected_accepts_closed_typeahead_value(self) -> None:
        from core.platforms.ziprecruiter.driver import zr_combobox_selected

        self.assertTrue(zr_combobox_selected("United States", "united states (+1)"))
        self.assertFalse(zr_combobox_selected("Select...", "united states (+1)"))
        self.assertFalse(zr_combobox_selected("\u00a0", "yes"))

    def test_zr_required_text_message_consent_is_answered_no(self) -> None:
        q = "By selecting Yes, I consent to receive informational recruiting related text messages from Acme"
        # Optional SMS toggles can be skipped, but required ones resolve cleanly to "No".
        self.assertEqual(resolve_field_answer(q, {}, {}), "No")

    def test_never_skip_text_allowed_blocks_factual_and_allows_open_prompts(self) -> None:
        from core.common.form_filler import never_skip_text_allowed

        self.assertTrue(never_skip_text_allowed("Please list the microservices you built", "textarea"))
        self.assertFalse(never_skip_text_allowed("GPA (Undergraduate)*", "text"))
        self.assertFalse(never_skip_text_allowed("What is your desired salary?", "number"))
        self.assertFalse(never_skip_text_allowed("Are you authorized to work in the US?", "text"))
        self.assertFalse(never_skip_text_allowed("When can you start?", "date"))

    def test_lever_prefills_location_input_even_if_dropdown_label_is_loading(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.platforms.ats.lever import apply_to_job

        filled_selectors: dict[str, str] = {}
        typed: list[str] = []

        class _Loc:
            def __init__(self, sel: str) -> None:
                self._sel = sel
                self.first = self

            def count(self) -> int:
                return 1 if self._sel in ('input[name="location"]', '.dropdown-results .dropdown-location:visible, .dropdown-results a:visible, .dropdown-container a:visible') else 0

            def is_visible(self) -> bool:
                return self._sel == 'input[name="location"]'

            def input_value(self) -> str:
                return filled_selectors.get(self._sel, "")

            def click(self) -> None:
                if "dropdown-location" in self._sel:
                    filled_selectors['input[name="location"]'] = "".join(typed)

            def fill(self, val: str) -> None:
                filled_selectors[self._sel] = val

            def inner_text(self) -> str:
                return ""

        page = MagicMock()
        page.url = "https://jobs.lever.co/acme/1/apply"
        page.locator.side_effect = lambda sel: _Loc(sel)
        page.keyboard.type.side_effect = lambda s, **_kw: typed.append(s)
        with patch("core.platforms.ats.lever.goto_with_retry"), \
                patch("core.platforms.ats.lever.is_expired_posting", return_value=False), \
                patch("core.platforms.ats.lever.is_visible_captcha", return_value=False), \
                patch("core.platforms.ats.lever.eligibility.scan_page", return_value={}), \
                patch("core.platforms.ats.lever.eligibility.should_skip", return_value=False), \
                patch("core.platforms.ats.lever.find_visible_submit_button", return_value=_Loc("submit")), \
                patch("core.platforms.ats.lever.fill_form_fields", return_value=(True, 1, "")), \
                patch("core.platforms.ats.lever.first_empty_required", return_value=""):
            res = apply_to_job(page, page.url, {}, {"location": "Pune, Maharashtra, India"}, send=False)
        self.assertEqual(res["status"], "dry_run")
        self.assertEqual(filled_selectors.get('input[name="location"]'), "Pune, Maharashtra, India")


if __name__ == "__main__":
    unittest.main()
