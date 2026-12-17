"""Run against local HTML only. No accounts, network or real submissions."""
import os
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from core.platforms.ats import greenhouse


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
        self.assertEqual(page.locator("#submit_app").get_attribute("data-clicked"), "yes" if send else None)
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
