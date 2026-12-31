"""Run against local HTML only. No accounts, network or real submissions."""
import os
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from core.platforms.ats import ashby, greenhouse


@unittest.skipUnless(os.getenv("MK_BROWSER_TESTS") == "1", "opt-in Chromium suite")
class GreenhouseBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.engine = pw.chromium.launch(executable_path=os.getenv("MK_TEST_CHROMIUM") or None)
        cls.addClassCleanup(cls.engine.close)

    def exercise(self, send, response):
        page = self.engine.new_page()
        self.addCleanup(page.close)
        html = f"""<p>Our confirmation email says Thank you for applying.</p>
        <input id="first_name" required aria-label="First name">
        <button id="submit_app" type="button" onclick="this.dataset.clicked='yes';
        document.querySelector('output').textContent='{response}'">Submit application</button>
        <output></output>"""
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        with patch.object(greenhouse.evidence, "save_submission_evidence") as receipt:
            result = greenhouse.apply_to_job(
                page, "https://fixture.invalid/jobs/42?source=confirmation", {},
                {"firstName": "Ada"}, send=send, job_title="AI Engineer")
        self.assertEqual(page.locator("#first_name").input_value(), "Ada")
        self.assertEqual(page.locator("#submit_app").get_attribute("data-clicked"), "yes" if send and result["reason"] != "paused_before_submit" else None)
        self.assertEqual(receipt.call_count, int(result["status"] == "submitted"))
        return result

    def test_dry_run(self):
        self.assertEqual(self.exercise(False, "")["status"], "dry_run")

    def test_stale_text_and_query_are_not_confirmation(self):
        res = self.exercise(True, "")
        self.assertEqual(res["reason"], "greenhouse_no_confirmation")
        self.assertEqual(res["status"], "submission_unknown")

    def test_verification_precedes_confirmation(self):
        self.assertEqual(self.exercise(True, "Verification code required")["reason"],
                         "greenhouse_email_verification_required")

    def test_new_receipt(self):
        self.assertEqual(self.exercise(True, "Your application was submitted")["status"], "submitted")

    def test_pause_after_form_fill_prevents_click(self):
        with patch.dict(os.environ, {"MK_PAUSE": "1"}):
            self.assertEqual(self.exercise(True, "Your application was submitted")["reason"],
                             "paused_before_submit")

    def test_embedded_control_readiness(self):
        page = self.engine.new_page()
        self.addCleanup(page.close)
        page.set_content("""<iframe id="grnhse_iframe" srcdoc='<form id="application-form"></form>'></iframe>""")
        frame = greenhouse._resolve_greenhouse_root(page)
        self.assertFalse(greenhouse._greenhouse_form_ready(frame))
        frame.locator("form").evaluate("f => f.innerHTML = '<input id=first_name>'")
        self.assertTrue(greenhouse._greenhouse_form_ready(frame))

    def test_ashby_city_match_never_substitutes_country_or_remote(self):
        page = self.engine.new_page()
        self.addCleanup(page.close)
        page.set_content("""
            <div data-field-path="_systemfield_location"><input role="combobox"></div>
            <div role="option">Portland, Oregon, USA</div>
            <div role="option" onclick="document.querySelector('input').value=this.innerText">
              Portland, Victoria, Australia</div>""")
        self.assertFalse(ashby._select_known_city(page, {}, {"city": "Remote"}))
        self.assertFalse(ashby._select_known_city(page, {"City": "USA"}, {"country": "USA"}))
        self.assertEqual(page.input_value("input"), "")
        self.assertFalse(ashby._select_known_city(page, {"City": "Portland"}, {}))
        self.assertTrue(ashby._select_known_city(page, {"City": "Portland"}, {"country": "Australia"}))
        self.assertEqual(page.input_value("input"), "Portland, Victoria, Australia")

    def test_ashby_rejects_ambiguous_and_conflicting_locations(self):
        page = self.engine.new_page()
        self.addCleanup(page.close)
        page.set_content("""
            <div data-field-path="_systemfield_location"><input role="combobox"></div>
            <div role="option" onclick="document.body.dataset.chosen='yes'">Portland, Oregon, USA</div>
            <div role="option" onclick="document.body.dataset.chosen='yes'">Portland, Maine, USA</div>""")
        self.assertFalse(ashby._select_known_city(page, {"City": "Portland"}, {"country": "US"}))
        page.locator('[role=option]').last.evaluate("el => el.remove()")
        self.assertFalse(ashby._select_known_city(page, {"City": "Portland"}, {"country": "Australia"}))
        self.assertIsNone(page.locator("body").get_attribute("data-chosen"))
        page.locator("input").fill("Portland, Oregon, USA")
        self.assertFalse(ashby._select_known_city(page, {"City": "Portland"}, {"country": "Australia"}))
        self.assertTrue(ashby._select_known_city(page, {"City": "Portland"}, {"country": "United States"}))

    def test_ashby_city_country_alias_matches(self):
        """'UK' must match an option that ends with 'United Kingdom'."""
        page = self.engine.new_page()
        self.addCleanup(page.close)
        page.set_content("""
            <div data-field-path="_systemfield_location"><input role="combobox"></div>
            <div role="option" onclick="document.querySelector('input').value=this.innerText">
              London, England, United Kingdom</div>
            <div role="option" onclick="document.querySelector('input').value=this.innerText">
              London, Ontario, Canada</div>""")
        self.assertTrue(ashby._select_known_city(page, {"City": "London"}, {"country": "UK"}))
        self.assertEqual(page.input_value("input"), "London, England, United Kingdom")

    def test_ashby_city_country_label_mismatch_uses_unique_city(self):
        """'United States' vs 'Portland, Oregon, USA': a unique city match must win."""
        page = self.engine.new_page()
        self.addCleanup(page.close)
        page.set_content("""
            <div data-field-path="_systemfield_location"><input role="combobox"></div>
            <div role="option" onclick="document.querySelector('input').value=this.innerText">
              Portland, Oregon, USA</div>""")
        self.assertTrue(ashby._select_known_city(page, {"City": "Portland"},
                                                {"country": "United States"}))
        self.assertEqual(page.input_value("input"), "Portland, Oregon, USA")
