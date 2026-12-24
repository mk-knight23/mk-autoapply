"""Tests for Indeed SmartApply confirmation detection/polling (fake Page)."""

from __future__ import annotations

import unittest

from core.platforms.indeed.driver import _is_submitted, _wait_for_submission_confirmation


class _FakeContext:
    def __init__(self, page):
        self.pages = [page]


class _FakePage:
    def __init__(self, url="https://smartapply.indeed.com/form", text=""):
        self.url = url
        self.text = text
        self.context = _FakeContext(self)
        self.waits = 0
        self._on_wait = None

    def evaluate(self, _script):
        return self.text

    def wait_for_timeout(self, ms):
        self.waits += 1
        if self._on_wait:
            self._on_wait(self)


class IndeedConfirmationTests(unittest.TestCase):
    def test_confirmation_phrases(self):
        for phrase in (
            "Your application has been submitted",
            "Application submitted",
            "Thanks for applying!",
            "Thank you for applying",
            "Application received",
            "You've applied to Acme",
            "Application successfully submitted",
        ):
            page = _FakePage(text=phrase)
            self.assertTrue(_is_submitted(page), phrase)

    def test_non_confirmation_not_detected(self):
        page = _FakePage(text="Continue to contact information. Review your application before submit.")
        self.assertFalse(_is_submitted(page))

    def test_polling_waits_for_late_confirmation(self):
        page = _FakePage(text="Review your application")
        page._on_wait = lambda p: setattr(p, "text", "Application submitted") if p.waits >= 2 else None
        self.assertTrue(_wait_for_submission_confirmation(page, baseline=None, preexisting_pages=set(), timeout_s=3.0))
        self.assertGreaterEqual(page.waits, 2)

    def test_polling_returns_false_on_timeout(self):
        page = _FakePage(text="Review your application")
        self.assertFalse(_wait_for_submission_confirmation(page, baseline=None, preexisting_pages=set(), timeout_s=0.0))

    def test_post_apply_url_detected(self):
        page = _FakePage(url="https://smartapply.indeed.com/post-apply/abc")
        self.assertTrue(_is_submitted(page))


if __name__ == "__main__":
    unittest.main()
