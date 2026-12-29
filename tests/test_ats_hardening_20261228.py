"""Fake-object tests for the Greenhouse readiness and Ashby validation hardening.

No Playwright browser is imported: fake page/root objects mimic the locator surface the
drivers use (count/nth/first/is_visible/get_attribute/inner_text/evaluate).
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from core.common import lifecycle
from core.platforms.ats import ashby, greenhouse


class FakeElement:
    def __init__(self, visible=True, attrs=None, text=""):
        self.visible = visible
        self.attrs = dict(attrs or {})
        self.text = text

    def is_visible(self):
        return self.visible

    def get_attribute(self, name):
        return self.attrs.get(name)

    def inner_text(self, timeout=None):
        return self.text

    def evaluate(self, script):
        return self.attrs.get("label_text", "")


class FakeLocator:
    def __init__(self, items=None):
        self._items = list(items or [])

    @property
    def first(self):
        return FakeLocator(self._items[:1])

    def nth(self, index):
        return FakeLocator(self._items[index:index + 1])

    def count(self):
        return len(self._items)

    def is_visible(self):
        return bool(self._items) and self._items[0].is_visible()

    def get_attribute(self, name):
        return self._items[0].get_attribute(name) if self._items else None

    def inner_text(self, timeout=None):
        return self._items[0].inner_text() if self._items else ""

    def evaluate(self, script):
        return self._items[0].evaluate(script) if self._items else ""


class FakePage:
    """Selector -> list[FakeElement] map. Unknown selectors match nothing."""

    def __init__(self, selector_map=None):
        self.selector_map = dict(selector_map or {})
        self.waits = []
        self.url = ""

    def locator(self, selector):
        return FakeLocator(self.selector_map.get(selector, []))

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def wait_for_selector(self, selector, timeout=None):
        return None


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now


class ClockAdvancingPage(FakePage):
    """Advances a fake clock by 0.4s per wait_for_timeout (mirrors _poll_for_form_ready)."""

    def __init__(self, clock, selector_map=None):
        super().__init__(selector_map)
        self.clock = clock

    def wait_for_timeout(self, ms):
        super().wait_for_timeout(ms)
        self.clock.now += 0.4


class LateReadyPage(ClockAdvancingPage):
    """Only exposes the client-rendered React first-name field after `delay_s`."""

    REACT_FIRST_NAME = 'input[name="job_application[first_name]"]'

    def __init__(self, clock, delay_s):
        super().__init__(clock)
        self.start = clock.now
        self.delay_s = delay_s

    def locator(self, selector):
        if selector == self.REACT_FIRST_NAME and (self.clock.now - self.start) >= self.delay_s:
            return FakeLocator([FakeElement(visible=True, attrs={"aria-label": "First Name"})])
        return FakeLocator([])


class GreenhouseReadinessTests(unittest.TestCase):
    def test_readiness_selectors_include_react_input_and_form_container(self):
        self.assertIn('input[name="job_application[first_name]"]', greenhouse._GREENHOUSE_READY_SELECTORS)
        self.assertIn("form#application-form input:visible", greenhouse._GREENHOUSE_READY_SELECTORS)

    def test_legacy_readiness_selectors_preserved(self):
        for sel in ("#first_name", 'input[name="first_name"]', 'input[type="file"]', 'input[role="combobox"]'):
            self.assertIn(sel, greenhouse._GREENHOUSE_READY_SELECTORS)

    def test_react_first_name_field_is_ready_immediately(self):
        page = FakePage({GreenhouseReadinessTests._react(): [FakeElement(visible=True)]})
        self.assertTrue(greenhouse._greenhouse_form_ready(page))
        self.assertTrue(greenhouse._wait_for_form_ready(page, page, timeout_s=1.0))
        self.assertEqual(page.waits, [])

    @staticmethod
    def _react():
        return 'input[name="job_application[first_name]"]'

    def test_empty_hidden_application_shell_is_not_ready(self):
        page = FakePage({"form#application-form": [FakeElement(visible=False)]})
        self.assertFalse(greenhouse._greenhouse_form_ready(page))

    def test_hidden_legacy_field_is_not_ready(self):
        page = FakePage({"#first_name": [FakeElement(visible=False)]})
        self.assertFalse(greenhouse._greenhouse_form_ready(page))

    def test_second_bounded_wait_picks_up_late_react_form(self):
        clock = FakeClock()
        page = LateReadyPage(clock, delay_s=12.5)  # after the 12s first window, inside the second
        with mock.patch.object(greenhouse.time, "time", side_effect=clock.time):
            ready = greenhouse._wait_for_form_ready(page, page)  # default timeout_s=12.0
        self.assertTrue(ready)
        # 12s first window + ~0.5s into the second wait; bounded and far under 12+18.
        self.assertLessEqual(clock.now - 1000.0, 14.0)
        self.assertLess(len(page.waits), 60)

    def test_second_wait_is_bounded_when_form_never_appears(self):
        clock = FakeClock()
        page = ClockAdvancingPage(clock)
        with mock.patch.object(greenhouse.time, "time", side_effect=clock.time):
            ready = greenhouse._wait_for_form_ready(page, page, timeout_s=1.0)
        self.assertFalse(ready)
        elapsed = clock.now - 1000.0
        self.assertGreaterEqual(elapsed, 18.0)  # used the additional bounded wait
        self.assertLessEqual(elapsed, 1.0 + greenhouse._SECOND_WAIT_TIMEOUT_S + 0.8)
        self.assertLessEqual(len(page.waits), 60)  # finite polling, no infinite loop


class AshbyValidationHardeningTests(unittest.TestCase):
    def test_names_aria_invalid_field_in_generic_banner_reason(self):
        page = FakePage({
            'input[aria-invalid="true"]:visible': [FakeElement(attrs={"aria-label": "Email"})],
        })
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: Email — Your form needs corrections")

    def test_names_field_via_associated_label_text(self):
        page = FakePage({
            'input[aria-invalid="true"]:visible': [
                FakeElement(attrs={"name": "_systemfield_location", "label_text": "Work authorization"}),
            ],
        })
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: Work authorization — Your form needs corrections")

    def test_names_visible_error_text_element_inside_invalid_field(self):
        page = FakePage({
            '[aria-invalid="true"]:visible': [
                FakeElement(text="Resume is required\nPlease attach a PDF"),
            ],
        })
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: Resume is required — Your form needs corrections")

    def test_inline_error_text_near_input_used_when_no_aria_invalid(self):
        page = FakePage({
            '[role="alert"]:visible': [FakeElement(text="Phone number is invalid")],
            'input[aria-invalid="true"]:visible': [],
        })
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: Phone number is invalid — Your form needs corrections")

    def test_skips_hidden_invalid_field_and_uses_next_visible_one(self):
        page = FakePage({
            'input[aria-invalid="true"]:visible': [
                FakeElement(visible=False, attrs={"aria-label": "Hidden field"}),
                FakeElement(visible=True, attrs={"aria-label": "LinkedIn URL"}),
            ],
        })
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: LinkedIn URL — Your form needs corrections")

    def test_falls_back_to_old_reason_when_no_field_found(self):
        page = FakePage()
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: Your form needs corrections")

    def test_generic_banner_alone_is_not_repeated_as_field(self):
        page = FakePage({
            '[role="alert"]:visible': [FakeElement(text="Your form needs corrections")],
        })
        reason = ashby._ashby_validation_reason("Your form needs corrections", page)
        self.assertEqual(reason, "ashby_validation: Your form needs corrections")

    def test_non_generic_validation_error_is_unchanged(self):
        page = FakePage({
            'input[aria-invalid="true"]:visible': [FakeElement(attrs={"aria-label": "Email"})],
        })
        reason = ashby._ashby_validation_reason("Please upload a resume", page)
        self.assertEqual(reason, "ashby_validation: Please upload a resume")

    def test_driver_returns_field_named_reason_after_submit_validation_banner(self):
        banner = "Your form needs corrections"
        page = FakePage({
            'input[aria-invalid="true"]:visible': [FakeElement(attrs={"aria-label": "Email"})],
            "body": [FakeElement(text=banner)],
        })
        submit = mock.Mock()
        baseline = SimpleNamespace(baseline_available=True, old_path="", previous_matches=set())

        with mock.patch.object(ashby, "goto_with_retry"), \
             mock.patch.object(ashby, "is_expired_posting", return_value=False), \
             mock.patch.object(ashby, "is_visible_captcha", return_value=False), \
             mock.patch.object(ashby.eligibility, "scan_page", return_value={"verdict": "eligible"}), \
             mock.patch.object(ashby.eligibility, "should_skip", return_value=False), \
             mock.patch.object(ashby, "find_visible_submit_button", return_value=submit), \
             mock.patch.object(ashby, "fill_form_fields", return_value=(True, 3, "")), \
             mock.patch.object(ashby, "_select_known_city", return_value=True), \
             mock.patch.object(ashby, "first_empty_required", return_value=""), \
             mock.patch.object(ashby, "dismiss_cookie_banner"), \
             mock.patch.object(ashby, "capture_submission_baseline", return_value=baseline), \
             mock.patch.object(ashby, "extract_visible_validation_error", return_value=banner), \
             mock.patch.object(lifecycle, "resolve_submission_tab"):
            result = ashby.apply_to_job(
                page,
                "https://jobs.ashbyhq.com/acme/123",
                {},
                {},
                send=True,
                job_title="AI Engineer",
                company="Acme",
            )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "ashby_validation: Email — Your form needs corrections")
        self.assertEqual(result["url"], "https://jobs.ashbyhq.com/acme/123")
        self.assertEqual(result["filled"], 3)
        submit.click.assert_called_once()


if __name__ == "__main__":
    unittest.main()
