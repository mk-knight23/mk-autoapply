"""ZipRecruiter modal reason/repair + Wellfound/HiringCafe expired-posting tests.

Uses plain fakes only (no Playwright browser).
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from core.direct import generic
from core.platforms.ziprecruiter.driver import (
    zr_modal_repair_plan,
    zr_modal_unanswered_reason,
)

PROFILE = {
    "city": "Pune",
    "state": "Maharashtra",
    "country": "India",
    "race": "Asian",
}


class ZipRecruiterModalReasonTest(unittest.TestCase):
    def test_unknown_required_modal_field_names_label(self) -> None:
        fields = [
            {
                "idx": 0,
                "tag": "INPUT",
                "type": "text",
                "name": "custom_q1",
                "id": "custom_q1",
                "label": "Favorite superpower",
                "required": True,
                "value": "",
            }
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, ["Favorite superpower"])
        self.assertEqual(
            zr_modal_unanswered_reason(unresolved),
            "unanswered_required_question: Favorite superpower",
        )

    def test_missing_labels_fall_back_to_legacy_reason(self) -> None:
        fields = [
            {"idx": 0, "tag": "INPUT", "type": "text", "name": "q_1", "id": "", "label": "", "required": True, "value": ""}
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, [])
        self.assertEqual(
            zr_modal_unanswered_reason(unresolved),
            "unanswered_required_question: custom_modal_fields",
        )
        self.assertEqual(
            zr_modal_unanswered_reason([]),
            "unanswered_required_question: custom_modal_fields",
        )

    def test_known_labels_resolve_through_shared_rules(self) -> None:
        fields = [
            {"idx": 0, "tag": "SELECT", "type": "select-one", "name": "ethnicity", "id": "eth",
             "label": "Ethnicity", "required": True, "value": ""},
            {"idx": 1, "tag": "INPUT", "type": "text", "name": "loc", "id": "loc",
             "label": "Where are you located?", "required": True, "value": ""},
            {"idx": 2, "tag": "INPUT", "type": "text", "name": "pay", "id": "pay",
             "label": "What is your desired pay?", "required": True, "value": ""},
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(unresolved, [])
        self.assertEqual(
            [(idx, label) for idx, label, _ans in repairs],
            [(0, "Ethnicity"), (1, "Where are you located?"), (2, "What is your desired pay?")],
        )
        self.assertEqual(repairs[0][2], "Asian")
        self.assertEqual(repairs[1][2], "Pune, India")
        self.assertTrue(repairs[2][2])

    def test_filled_fields_are_ignored(self) -> None:
        fields = [
            {"idx": 0, "tag": "INPUT", "type": "text", "name": "a", "id": "a",
             "label": "Ethnicity", "required": True, "value": "Asian"},
            {"idx": 1, "tag": "SELECT", "type": "select-one", "name": "b", "id": "b",
             "label": "Where are you located?", "required": True, "value": "Pune, India"},
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, [])

    def test_required_fields_preferred_over_optional(self) -> None:
        fields = [
            {"idx": 0, "tag": "INPUT", "type": "text", "name": "opt", "id": "opt",
             "label": "Optional mystery", "required": False, "value": ""},
            {"idx": 1, "tag": "INPUT", "type": "text", "name": "req", "id": "req",
             "label": "Ethnicity", "required": True, "value": ""},
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual([(idx, ans) for idx, _lbl, ans in repairs], [(1, "Asian")])
        self.assertEqual(unresolved, [])

    def test_combobox_button_cannot_be_filled_but_is_named(self) -> None:
        fields = [
            {"idx": 0, "tag": "BUTTON", "type": "combobox", "name": "", "id": "",
             "label": "Which shift works best?", "required": True, "value": "Select"},
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, ["Which shift works best?"])
        self.assertEqual(
            zr_modal_unanswered_reason(unresolved),
            "unanswered_required_question: Which shift works best?",
        )


class _FakeLocator:
    def __init__(self, text: str = "") -> None:
        self._text = text

    @property
    def first(self) -> "_FakeLocator":
        return self

    def inner_text(self, timeout: int | None = None) -> str:
        return self._text

    def count(self) -> int:
        return 0

    def is_visible(self) -> bool:
        return False

    def click(self, timeout: int | None = None) -> None:
        return None


class _FakePage:
    def __init__(self, title: str, body: str, url: str = "https://example.com/job") -> None:
        self._title = title
        self._body = body
        self.url = url
        self.visited: list[str] = []

    def goto(self, url: str, **kwargs) -> None:
        self.visited.append(url)

    def wait_for_timeout(self, ms: int) -> None:
        return None

    def title(self) -> str:
        return self._title

    def locator(self, selector: str) -> _FakeLocator:
        if selector == "body" or selector.startswith("body"):
            return _FakeLocator(self._body)
        return _FakeLocator("")

    def evaluate(self, *args, **kwargs):
        return ""


class GenericExpiredPostingTest(unittest.TestCase):
    def _run_generic(self, page: _FakePage, job_url: str) -> dict:
        with patch("core.direct.generic.is_visible_captcha", return_value=False), \
             patch("core.direct.generic.dismiss_cookie_banner"), \
             patch("core.direct.generic.fill_form_fields", return_value=(True, 0, "")), \
             patch("core.direct.generic.find_visible_submit_button", return_value=None):
            return generic._apply_generic_form_impl(page, job_url, {}, {}, send=False)

    def test_expired_posting_wins_over_no_submit_button(self) -> None:
        closed_markers = (
            "Sorry, this job posting is no longer active.",
            "The job you are looking for is no longer open.",
            "This position has been filled.",
        )
        for url in ("https://wellfound.com/jobs/123", "https://hiringcafe.com/job/x"):
            for marker in closed_markers:
                page = _FakePage("Careers", marker, url=url)
                res = self._run_generic(page, url)
                self.assertEqual(res["status"], "skipped")
                self.assertEqual(res["reason"], "expired_posting")
                self.assertEqual(set(res.keys()), {"status", "reason", "application_id", "url"})

    def test_already_applied_posting_reason(self) -> None:
        page = _FakePage("Careers", "You have already applied to this job.")
        res = self._run_generic(page, "https://wellfound.com/jobs/123")
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "already_applied")

    def test_normal_page_still_returns_no_submit_button(self) -> None:
        page = _FakePage("Careers", "Join our team as an AI Engineer in Pune.")
        res = self._run_generic(page, "https://hiringcafe.com/job/x")
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "no_submit_button")
        self.assertEqual(set(res.keys()), {"status", "reason", "application_id", "url"})

    def test_unavailable_posting_reason_helper(self) -> None:
        self.assertEqual(
            generic.unavailable_posting_reason(_FakePage("404 Not Found", "Job not found")),
            "expired_posting",
        )
        self.assertEqual(
            generic.unavailable_posting_reason(_FakePage("Careers", "You've already applied.")),
            "already_applied",
        )
        self.assertEqual(
            generic.unavailable_posting_reason(_FakePage("Careers", "Open roles")),
            "",
        )


if __name__ == "__main__":
    unittest.main()
