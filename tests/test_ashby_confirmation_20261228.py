"""Fake-page tests for Ashby post-submit confirmation hardening.

No Playwright browser or Playwright imports here: fake page objects mimic the
locator surface the driver uses (locator/count/nth/first/is_visible/inner_text).
"""

import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse

from core.common import lifecycle
from core.platforms.ats import ashby

JOB_URL = "https://jobs.ashbyhq.com/acme/123/application"


class _El:
    def __init__(self, text=""):
        self.text = text

    def is_visible(self):
        return True

    def inner_text(self, timeout=None):
        if isinstance(self.text, Exception):
            raise self.text
        return self.text

    def get_attribute(self, name):
        return None


class _Loc:
    def __init__(self, items=None):
        self.items = list(items or [])

    @property
    def first(self):
        return _Loc(self.items[:1])

    def nth(self, index):
        return _Loc(self.items[index:index + 1])

    def count(self):
        return len(self.items)

    def is_visible(self):
        return bool(self.items) and self.items[0].is_visible()

    def inner_text(self, timeout=None):
        if not self.items:
            return ""
        return self.items[0].inner_text(timeout=timeout)


class FakeAshbyPage:
    def __init__(self, body_text="", url=JOB_URL, headings=None, form_visible=True, body_error=None):
        self.body_text = body_text
        self.url = url
        self.headings = list(headings or [])
        self.form_visible = form_visible
        self.body_error = body_error
        self.waits = []

    def locator(self, selector):
        if selector == "body":
            if self.body_error is not None:
                return _Loc([_El(self.body_error)])
            return _Loc([_El(self.body_text)])
        if selector == "h1, h2, h3":
            return _Loc([_El(t) for t in self.headings])
        if selector == 'input[name="_systemfield_name"]:visible':
            return _Loc([_El("")]) if self.form_visible else _Loc([])
        return _Loc([])

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def wait_for_selector(self, selector, timeout=None):
        return None


def _previous_matches(text):
    return {m.casefold() for m in ashby._CONFIRM_RE.findall(text or "")}


def _run(page, *, post_text=None, post_url=None, post_headings=None, form_gone=False):
    """Drive ashby.apply_to_job against a fake page; Apply click swaps page state."""
    baseline = SimpleNamespace(
        baseline_available=True,
        old_path=urlparse(page.url).path.rstrip("/").lower(),
        previous_matches=_previous_matches(page.body_text),
    )
    submit = mock.Mock()

    def _click(*_a, **_kw):
        if post_text is not None:
            page.body_text = post_text
        if post_url is not None:
            page.url = post_url
        if post_headings is not None:
            page.headings = list(post_headings)
        if form_gone:
            page.form_visible = False

    submit.click.side_effect = _click

    def _find_submit(pg, _selectors):
        return submit if pg.form_visible else None

    with mock.patch.object(ashby, "goto_with_retry"), \
         mock.patch.object(ashby, "is_expired_posting", return_value=False), \
         mock.patch.object(ashby, "is_visible_captcha", return_value=False), \
         mock.patch.object(ashby.eligibility, "scan_page", return_value={"verdict": "eligible"}), \
         mock.patch.object(ashby.eligibility, "should_skip", return_value=False), \
         mock.patch.object(ashby, "find_visible_submit_button", side_effect=_find_submit), \
         mock.patch.object(ashby, "fill_form_fields", return_value=(True, 4, "")), \
         mock.patch.object(ashby, "_select_known_city", return_value=True), \
         mock.patch.object(ashby, "first_empty_required", return_value=""), \
         mock.patch.object(ashby, "dismiss_cookie_banner"), \
         mock.patch.object(ashby, "capture_submission_baseline", return_value=baseline), \
         mock.patch.object(ashby, "extract_visible_validation_error", return_value=""), \
         mock.patch.object(ashby.evidence, "save_submission_evidence", return_value=None), \
         mock.patch.object(lifecycle, "resolve_submission_tab"):
        return ashby.apply_to_job(
            page,
            "https://jobs.ashbyhq.com/acme/123",
            {},
            {},
            send=True,
            job_title="AI Engineer",
            company="Acme",
        )


PRE_FORM_TEXT = "AI Engineer\nSubmit Application\nPlease complete the form."


class ConfirmRegexTests(unittest.TestCase):
    def test_common_confirmation_wording_matches(self):
        phrases = (
            "Application submitted",
            "Your application has been submitted",
            "Application successfully submitted",
            "submitted successfully",
            "Thank you for applying!",
            "Thank you for your application",
            "Thanks for your application",
            "We have received your application",
            "We received your application",
            "We've received your application",
            "Your application has been received",
            "Application received",
            "We've got your application",
        )
        for phrase in phrases:
            self.assertIsNotNone(ashby._CONFIRM_RE.search(phrase), phrase)

    def test_non_confirmation_wording_does_not_match(self):
        for phrase in (
            "Thank you for your interest in Acme",
            "Submit your application below",
            "Application form",
            "Please complete your application",
        ):
            self.assertIsNone(ashby._CONFIRM_RE.search(phrase), phrase)


class ConfirmTextSignalTests(unittest.TestCase):
    def test_new_confirmation_text_marks_submitted(self):
        for phrase in (
            "Thank you for applying!",
            "Thank you for your application",
            "We received your application",
            "Your application has been received",
            "Application submitted successfully",
            "We've got your application",
        ):
            with self.subTest(phrase=phrase):
                page = FakeAshbyPage(body_text=PRE_FORM_TEXT)
                result = _run(page, post_text=f"AI Engineer\n{phrase}")
                self.assertEqual(result["status"], "submitted")
                self.assertEqual(result["reason"], "ashby_submitted")
                self.assertEqual(result["url"], "https://jobs.ashbyhq.com/acme/123")
                self.assertEqual(result["filled"], 4)
                self.assertEqual(set(result), {"status", "reason", "url", "filled"})

    def test_confirmation_below_long_job_description_is_seen(self):
        long_text = "About the role. " * 400  # ~6400 chars, past the old 4000-char slice
        page = FakeAshbyPage(body_text=long_text + "\nSubmit Application")
        result = _run(page, post_text=long_text + "\nWe've received your application.")
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["reason"], "ashby_submitted")

    def test_preexisting_confirmation_text_alone_does_not_confirm(self):
        stale = "FAQ: Thank you for applying only once — duplicate applications are ignored."
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT + "\n" + stale)
        result = _run(page, post_text=PRE_FORM_TEXT + "\n" + stale)
        self.assertEqual(result["status"], "submission_unknown")
        self.assertEqual(result["reason"], "ashby_unknown_result_after_submit")

    def test_no_signal_keeps_existing_unknown_behaviour_and_is_bounded(self):
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT)
        result = _run(page, post_text=PRE_FORM_TEXT)
        self.assertEqual(result["status"], "submission_unknown")
        self.assertEqual(result["reason"], "ashby_unknown_result_after_submit")
        self.assertEqual(result["url"], "https://jobs.ashbyhq.com/acme/123")
        self.assertEqual(result["filled"], 4)
        self.assertEqual(len(page.waits), 1 + ashby._CONFIRM_POLL_ATTEMPTS)
        self.assertLessEqual(len(page.waits), 12)

    def test_heading_fallback_when_body_unreadable(self):
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT, body_error=ashby.PlaywrightError("detached"))
        result = _run(page, post_headings=["Thank you for applying!"])
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["reason"], "ashby_submitted")

    def test_unreadable_body_without_heading_is_bounded_unknown(self):
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT, body_error=ashby.PlaywrightError("detached"))
        result = _run(page)
        self.assertEqual(result["status"], "submission_unknown")
        self.assertEqual(result["reason"], "ashby_unknown_result_after_submit")
        self.assertEqual(len(page.waits), 1 + ashby._CONFIRM_POLL_ATTEMPTS)

    def test_form_gone_with_preexisting_wording_is_unknown(self):
        wording = "Thank you for applying — see FAQ above the form."
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT + "\n" + wording)
        result = _run(page, form_gone=True)
        self.assertEqual(result["status"], "submission_unknown")
        self.assertEqual(result["reason"], "ashby_unknown_result_after_submit")

    def test_form_gone_without_confirmation_wording_stays_unknown(self):
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT)
        result = _run(page, post_text="This page could not be loaded.", form_gone=True)
        self.assertEqual(result["status"], "submission_unknown")
        self.assertEqual(result["reason"], "ashby_unknown_result_after_submit")


class ConfirmUrlSignalTests(unittest.TestCase):
    def test_confirmation_paths_confirm_on_change(self):
        for new_url in (
            "https://jobs.ashbyhq.com/acme/123/thanks",
            "https://jobs.ashbyhq.com/acme/123/confirmation",
            "https://jobs.ashbyhq.com/acme/123/submitted",
            "https://jobs.ashbyhq.com/acme/123/application/thanks",
            "https://jobs.ashbyhq.com/acme/123/application-submitted",
        ):
            with self.subTest(url=new_url):
                page = FakeAshbyPage(body_text=PRE_FORM_TEXT)
                result = _run(page, post_text=PRE_FORM_TEXT, post_url=new_url)
                self.assertEqual(result["status"], "submitted")
                self.assertEqual(result["reason"], "ashby_submitted")

    def test_query_string_and_unchanged_path_do_not_confirm(self):
        page = FakeAshbyPage(body_text=PRE_FORM_TEXT)
        result = _run(
            page,
            post_text=PRE_FORM_TEXT,
            post_url="https://jobs.ashbyhq.com/acme/123/application?submitted=true",
        )
        self.assertEqual(result["status"], "submission_unknown")

    def test_path_helper_rejects_lookalike_segments(self):
        self.assertFalse(ashby._path_confirms_submission("https://x/acme/thanksgiving", "/acme/1"))
        self.assertFalse(ashby._path_confirms_submission("https://x/acme/thanksgiving", "/acme/thanksgiving"))
        self.assertFalse(ashby._path_confirms_submission("https://x/acme/submitted", "/acme/submitted"))
        self.assertFalse(ashby._path_confirms_submission("https://x/acme/1/thanks", "/acme/1/thanks"))
        self.assertFalse(ashby._path_confirms_submission("https://x/acme/1/application", "/acme/1/application"))
        self.assertTrue(ashby._path_confirms_submission("https://x/acme/1/thanks", "/acme/1/application"))


if __name__ == "__main__":
    unittest.main()
