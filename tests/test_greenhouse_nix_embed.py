"""Regression test for the N-iX/CF7 "Easy apply" panel behind form_not_ready.

The fixture is the real markup shape from careers.n-ix.com: a Contact-Form-7 form with
#fullNameInput/#surname/#emailInput, a country select, a reCAPTCHA v2 anchor, and a
collapsed `.apply-form-sm` panel revealed by `.form-toggler`. The CV file input sits in
`.attach-file`, which the site CSS hides until the "attach my CV" checkbox is clicked.

The harness is a tiny DOM/locator simulator (lxml + cssselect) so the test runs offline
with no browser and no network; it models the two site CSS rules and the toggle behavior.
"""
import re
import unittest
from pathlib import Path
from unittest import mock

import cssselect
from lxml import html as lxml_html

from core.platforms.ats import greenhouse

FIXTURE = Path(__file__).parent / "fixtures" / "greenhouse_nix_embed.html"


class _Locator:
    def __init__(self, page, selector, items=None):
        self.page = page
        self.selector = selector
        self._items = list(items if items is not None else self._match(selector))

    def _match(self, selector):
        text_needle = None
        m = re.search(r':has-text\(["\'](.*?)["\']\)', selector)
        if m:
            text_needle = m.group(1)
            selector = selector[: m.start()] + selector[m.end():]
        visible = selector.endswith(":visible")
        if visible:
            selector = selector[: -len(":visible")]
        try:
            xpath = cssselect.GenericTranslator().css_to_xpath(selector)
        except Exception:
            return []
        els = self.page.tree.xpath(xpath)
        if text_needle:
            needle = text_needle.lower()
            els = [e for e in els if needle in (e.text_content() or "").lower()]
        if visible:
            els = [e for e in els if self.page.is_visible(e)]
        return els

    @property
    def first(self):
        return _Locator(self.page, self.selector, self._items[:1])

    def nth(self, index):
        return _Locator(self.page, self.selector, self._items[index:index + 1])

    def count(self):
        return len(self._items)

    def is_visible(self):
        return bool(self._items) and self.page.is_visible(self._items[0])

    def click(self, timeout=None):
        if not self._items:
            raise AssertionError(f"cannot click empty locator for {self.selector!r}")
        el = self._items[0]
        self.page.clicks.append((self.selector, el))
        if "form-toggler" in (el.get("class") or ""):
            self.page.panel_open = True


class FixturePage:
    """Minimal Playwright Page/FrameLocator surface backed by the local fixture."""

    def __init__(self, html):
        self.tree = lxml_html.fromstring(html)
        self.panel_open = False
        self.clicks = []
        self.rules = self._parse_rules()

    def _parse_rules(self):
        rules = []
        for style in self.tree.xpath("//style"):
            text = style.text_content() or ""
            for selector, decl in re.findall(r"([^{}]+)\{([^{}]+)\}", text):
                if "display:none" in decl.replace(" ", ""):
                    rules.append(selector.strip())
        return rules

    def _hidden(self):
        hidden = set()
        for selector in self.rules:
            # Only the rule that hides the panel itself is toggled by the button;
            # nested rules (e.g. .attach-file) stay hidden until their own control.
            if selector.endswith(".apply-form-sm") and self.panel_open:
                continue
            try:
                xpath = cssselect.GenericTranslator().css_to_xpath(selector)
            except Exception:
                continue
            for el in self.tree.xpath(xpath):
                hidden.add(el)
                hidden.update(el.iterdescendants())
        return hidden

    def is_visible(self, el):
        return el is not None and el not in self._hidden()

    def locator(self, selector):
        return _Locator(self, selector)

    def xpath(self, expression):
        return self.tree.xpath(expression)

    def wait_for_timeout(self, ms):
        return None


class NixApplyPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = FIXTURE.read_text(encoding="utf-8")

    def _page(self):
        return FixturePage(self.html)

    def _root(self, page):
        return greenhouse._resolve_greenhouse_root(page)

    def test_fixture_is_the_nix_cf7_form(self):
        page = self._page()
        self.assertEqual(page.xpath('//form/@action'), ["/jobs/4498662101-devops-leader/#wpcf7-f203-p981148-o1"])
        self.assertEqual(page.xpath('//input[@id="fullNameInput"]/@name'), ["your-name"])
        self.assertEqual(page.xpath('//input[@id="attachFile"]/@type'), ["file"])
        self.assertEqual(len(page.xpath('//span[contains(@class,"g-recaptcha")]/@data-sitekey')), 1)
        self.assertEqual(page.xpath('//button[contains(@class,"form-toggler")]//text()'), ["Easy Apply"])

    def test_collapsed_panel_is_not_greenhouse_ready(self):
        page = self._page()
        root = self._root(page)
        self.assertIs(root, page)  # no Greenhouse iframe/fields on this host
        for sel in greenhouse._GREENHOUSE_READY_SELECTORS:
            self.assertFalse(greenhouse._visible_locator(root, sel), sel)
        self.assertFalse(greenhouse._greenhouse_form_ready(root))

    def test_toggler_reveals_cf7_panel_and_it_becomes_ready(self):
        page = self._page()
        root = self._root(page)
        self.assertFalse(greenhouse._greenhouse_form_ready(root))
        self.assertTrue(greenhouse._reveal_apply_form(page, root))
        self.assertTrue(greenhouse._greenhouse_form_ready(root))
        # The hidden CV file input is not what made it ready.
        self.assertFalse(greenhouse._visible_locator(root, 'input[type="file"]'))

    def test_nix_recaptcha_v2_is_a_hard_block(self):
        page = self._page()
        root = self._root(page)
        greenhouse._reveal_apply_form(page, root)
        self.assertTrue(greenhouse._recaptcha_v2_challenge(root, page))

    def test_no_toggler_means_no_fake_readiness(self):
        html = re.sub(r'<button[^>]*class="[^"]*form-toggler[^"]*"[^>]*>.*?</button>', "", self.html, flags=re.S)
        page = FixturePage(html)
        root = self._root(page)
        self.assertFalse(greenhouse._reveal_apply_form(page, root))
        self.assertFalse(greenhouse._greenhouse_form_ready(root))

    def test_apply_to_job_reports_captcha_not_form_not_ready(self):
        """The exact Nix path: collapsed CF7 panel + v2 challenge must not retry as form_not_ready."""
        page = self._page()
        with mock.patch.object(greenhouse, "goto_with_retry"), \
                mock.patch.object(greenhouse, "is_expired_posting", return_value=False), \
                mock.patch.object(greenhouse, "is_visible_captcha", return_value=False), \
                mock.patch.object(greenhouse.eligibility, "scan_page", return_value={"verdict": "ok"}), \
                mock.patch.object(greenhouse.eligibility, "should_skip", return_value=False):
            result = greenhouse.apply_to_job(
                page,
                "https://careers.n-ix.com/jobs/4498662101-devops-leader/",
                {},
                {"firstName": "Ada"},
                send=False,
            )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "captcha_challenge")
        self.assertNotEqual(result.get("reason"), "form_not_ready")


if __name__ == "__main__":
    unittest.main()