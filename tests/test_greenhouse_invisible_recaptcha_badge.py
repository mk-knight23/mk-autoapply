"""Regression: Greenhouse pages always carry the invisible reCAPTCHA badge.

The badge is an iframe titled "reCAPTCHA" with `size=invisible` (or `/enterprise/anchor`)
and Playwright reports it as visible. Matching it blocked every Greenhouse submission
as `captcha_challenge`. Only a checkbox-sized widget may block.
"""
from __future__ import annotations

import unittest

from core.platforms.ats import greenhouse


class _FakeLocator:
    def __init__(self, frames):
        self._frames = frames

    def count(self):
        return len(self._frames)

    def nth(self, i):
        frame = self._frames[i]

        class _El:
            def get_attribute(self, name):
                return frame.get(name) if name == "src" else None

        return _El()


class _FakeScope:
    def __init__(self, frames=None, visible_selector_hits=()):
        self._frames = frames or []
        self._hits = set(visible_selector_hits)

    def locator(self, selector):
        if selector == 'iframe[title="reCAPTCHA"]:visible':
            return _FakeLocator(self._frames)
        return _FakeLocator([])


class GreenhouseRecaptchaBadgeTest(unittest.TestCase):
    def test_invisible_badge_is_not_a_challenge(self):
        src = ("https://www.recaptcha.net/recaptcha/enterprise/anchor?ar=1&k=x"
               "&co=aHR0cHM6Ly9qb2ItYm9hcmRzLmdyZWVuaG91c2UuaW86NDQz&size=invisible&hl=en")
        self.assertFalse(greenhouse._iframe_src_is_v2_challenge(src))

    def test_api2_invisible_badge_is_not_a_challenge(self):
        src = "https://www.google.com/recaptcha/api2/anchor?k=x&size=invisible&hl=en"
        self.assertFalse(greenhouse._iframe_src_is_v2_challenge(src))

    def test_normal_checkbox_is_a_challenge(self):
        src = "https://www.google.com/recaptcha/api2/anchor?k=x&size=normal&hl=en"
        self.assertTrue(greenhouse._iframe_src_is_v2_challenge(src))

    def test_unrelated_iframe_is_never_a_challenge(self):
        self.assertFalse(greenhouse._iframe_src_is_v2_challenge("https://example.com/widget"))
        self.assertFalse(greenhouse._iframe_src_is_v2_challenge(""))

    def test_no_bare_title_selector(self):
        for sel in greenhouse._RECAPTCHA_V2_SELECTORS:
            if sel.startswith("iframe[title="):
                self.assertIn("size=", sel, f"unbounded reCAPTCHA badge selector: {sel}")

    def test_invisible_badge_scope_does_not_block(self):
        page = _FakeScope(frames=[{
            "src": "https://www.recaptcha.net/recaptcha/enterprise/anchor?size=invisible",
        }])
        self.assertFalse(greenhouse._recaptcha_v2_challenge(page, page))

    def test_visible_checkbox_scope_blocks(self):
        page = _FakeScope(frames=[{
            "src": "https://www.google.com/recaptcha/api2/anchor?k=x&size=normal",
        }])
        self.assertTrue(greenhouse._recaptcha_v2_challenge(page, page))


if __name__ == "__main__":
    unittest.main()
