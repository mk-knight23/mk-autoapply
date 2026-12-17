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


if __name__ == "__main__":
    unittest.main()
