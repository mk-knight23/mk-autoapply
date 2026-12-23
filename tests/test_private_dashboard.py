import json
import os
from pathlib import Path
import unittest

from scripts.tools.private_dashboard import render

FIX = Path(__file__).parent / "fixtures"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.ledger = json.loads((FIX / "ledger_projection.json").read_text())
        self.events = json.loads((FIX / "handler_evidence.json").read_text())

    def test_projection_redaction(self):
        html = render(self.ledger, self.events)
        for private in ("https://jobs.lever.co", self.ledger["candidate"]):
            self.assertNotIn(private, html)
        self.ledger["applications"][0]["title"] = "</script><script>alert(1)</script>"
        self.assertNotIn("<script>alert", render(self.ledger, None))

    def test_candidate_boundary(self):
        self.events["events"][0]["candidate"] = "b" * 32
        with self.assertRaises(ValueError):
            render(self.ledger, self.events)

    @unittest.skipUnless(os.getenv("MK_BROWSER_TESTS") == "1", "Chromium opt-in")
    def test_dashboard(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("MK_TEST_CHROMIUM") or None)
            page = browser.new_page()
            requests = []
            page.on("request", lambda req: requests.append(req.url))
            page.set_content(render(self.ledger, self.events))
            self.assertEqual(page.locator("#timeline article").count(), 2)
            page.get_by_text("Needs review", exact=True).first.click()
            self.assertEqual(page.locator("#timeline article").count(), 1)
            page.locator("button[data-view=company]").click()
            self.assertIn("Demo", page.locator("#list").inner_text())
            page.locator("#query").fill("unknown")
            self.assertEqual(page.locator("#list article").count(), 0)
            page.set_viewport_size({"width": 375, "height": 760})
            self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
            page.goto("about:blank")
            page.set_content(render(self.ledger, None))
            self.assertIn("Ledger only", page.locator("#stamp").inner_text())
            self.assertEqual(requests, [])
            browser.close()
