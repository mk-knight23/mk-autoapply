"""Indeed dead-posting reasons and Wellfound custom-question skip tests.

Plain fakes only (no Playwright browser).
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from core.platforms.indeed import driver as indeed_driver
from core.platforms.wellfound import driver as wf_driver


class _FakeBody:
    def __init__(self, text: str) -> None:
        self._text = text

    def inner_text(self, timeout: int = 2000) -> str:
        return self._text


class _FakeLocator:
    def __init__(self, text: str) -> None:
        self._text = text

    def first(self) -> "_FakeLocator":
        return self

    def inner_text(self, timeout: int = 2000) -> str:
        return self._text


class _FakeIndeedPage:
    def __init__(self, title: str = "Careers", body: str = "", url: str = "https://www.indeed.com/viewjob?jk=1"):
        self._title = title
        self._body = body
        self.url = url

    def title(self) -> str:
        return self._title

    def evaluate(self, _script: str, *args, **kwargs) -> str:
        return self._body

    def locator(self, selector: str) -> _FakeLocator:
        if selector == "body" or selector.startswith("body"):
            return _FakeLocator(self._body)
        return _FakeLocator("")


class IndeedUnavailablePostingReasonTest(unittest.TestCase):
    def test_expired_check_true_wins(self) -> None:
        page = _FakeIndeedPage("Careers", "Join our team as an AI Engineer in Pune.")
        with patch.object(indeed_driver, "is_expired_posting", return_value=True):
            self.assertEqual(indeed_driver.unavailable_posting_reason(page), "expired_posting")

    def test_expired_check_false_uses_body_markers(self) -> None:
        cases = (
            ("You have already applied to this job.", "already_applied"),
            ("This job has been closed by the employer.", "expired_posting"),
            ("Sorry, this position has been filled.", "expired_posting"),
        )
        for body, expected in cases:
            page = _FakeIndeedPage("Careers", body)
            with patch.object(indeed_driver, "is_expired_posting", return_value=False):
                self.assertEqual(indeed_driver.unavailable_posting_reason(page), expected, body)

    def test_healthy_page_returns_empty(self) -> None:
        page = _FakeIndeedPage("Careers", "Apply now for this AI Engineer role.")
        with patch.object(indeed_driver, "is_expired_posting", return_value=False):
            self.assertEqual(indeed_driver.unavailable_posting_reason(page), "")

    def test_fallback_when_expired_check_raises(self) -> None:
        page = _FakeIndeedPage("404 Not Found", "This job posting is no longer active.")
        with patch.object(indeed_driver, "is_expired_posting", side_effect=RuntimeError("boom")):
            self.assertEqual(indeed_driver.unavailable_posting_reason(page), "expired_posting")


def _wf_modal(questions: list[dict], question_sets: list | None = None) -> dict:
    return {
        "startup_id": "12345",
        "startup_name": "Acme",
        "title": "AI Engineer",
        "offsite_url": None,
        "already_applied": False,
        "candidate_note_required": False,
        "ai_assessment_required": False,
        "qualification_errors": [],
        "questions": questions,
        "question_sets": list(question_sets or []),
    }


class WellfoundCustomQuestionsTest(unittest.TestCase):
    def _apply(self, modal: dict, all_required: bool, answers: list | None = None) -> dict:
        with patch.object(wf_driver, "get_application_modal", return_value=modal), \
             patch.object(wf_driver, "company_guard_reason", return_value=""), \
             patch.object(wf_driver, "answer_questions", return_value=(all_required, list(answers or []))):
            return wf_driver.apply_to_job(
                page=None,
                job_id="999",
                answer_bank={},
                cover="",
                send=False,
                answers_path=None,
                cover_letter_only=True,
                profile={},
            )

    def test_answerable_required_question_proceeds(self) -> None:
        modal = _wf_modal([{"id": "q1", "question": "Are you authorized?", "required": True}])
        res = self._apply(modal, all_required=True, answers=[{"jobListingQuestionId": "q1", "answer": "Yes"}])
        self.assertEqual(res["status"], "ready")
        self.assertEqual(res["reason"], "dry_run")
        self.assertIsNotNone(res["payload"])

    def test_unanswerable_required_question_still_skips(self) -> None:
        modal = _wf_modal([{"id": "q1", "question": "Write a poem", "required": True}])
        res = self._apply(modal, all_required=False)
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "has_custom_questions_cover_letter_only")
        self.assertIsNone(res["payload"])

    def test_question_sets_remain_deterministic_skip(self) -> None:
        modal = _wf_modal([], question_sets=[{"id": "set1"}])
        res = self._apply(modal, all_required=True)
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "has_custom_questions_cover_letter_only")


if __name__ == "__main__":
    unittest.main()
