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

    def test_workspace_isolation(self):
        workspace = json.loads((FIX / "dashboard_workspace.json").read_text())
        for patch in ({"candidate": "b" * 32}, {"documents": [dict(workspace["documents"][0], ref="c" * 32)]}):
            with self.assertRaises(ValueError):
                render(self.ledger, None, workspace={**workspace, **patch})
        with self.assertRaises(ValueError):
            render(self.ledger, None, tasks={"scope": "another", "tasks": []})
        with self.assertRaises(ValueError):
            render(self.ledger, None, discovery={"source_coverage": {"test": {"duplicate": -1}}})

    @unittest.skipUnless(os.getenv("MK_BROWSER_TESTS") == "1", "Chromium opt-in")
    def test_workspace(self):
        from playwright.sync_api import sync_playwright

        workspace = json.loads((FIX / "dashboard_workspace.json").read_text())
        report = {"source_coverage": {"Board": {"eligible_for_rehearsal": 1, "duplicate": 3}}, "rows": ["secret"]}
        html = render(self.ledger, self.events, workspace=workspace, discovery=report)
        self.assertNotIn("secret", html)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("MK_TEST_CHROMIUM") or None)
            page = browser.new_page(viewport={"width": 375, "height": 760})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_content(html)

            def tab(name):
                page.locator(f'button[data-view="{name}"]').click()
                self.assertTrue(page.evaluate("document.body.scrollWidth<=innerWidth"))

            tab("company")
            page.locator("summary").click()
            self.assertIn("Review application receipt", page.locator("#list").inner_text())
            tab("docs")
            page.get_by_text("Preview", exact=True).last.click()
            self.assertIn("cover letter", page.locator("pre").inner_text())
            tab("sources")
            self.assertIn("25%", page.locator("#list").inner_text())
            tab("tasks")
            page.locator("#editor input").first.fill("New item")
            page.get_by_text("Save task").click()
            page.get_by_text("Complete", exact=True).first.click()
            self.assertEqual(page.get_by_text("Reopen").count(), 1)
            with page.expect_download() as dl:
                page.get_by_text("Download task snapshot").click()
            saved = json.loads(dl.value.path().read_text())
            self.assertEqual(len(saved["tasks"]), 2)
            self.assertIn("New item", render(self.ledger, None, tasks=saved))
            self.assertEqual(errors, [])
            browser.close()
