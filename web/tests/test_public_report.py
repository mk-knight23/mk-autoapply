"""Run after VITE_BASE=/mk-autoapply/ npm run build from the web directory."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))

from scripts.web.build_web_data import ledger_snapshot  # noqa: E402


class PublicReportTests(unittest.TestCase):
    def test_aggregates_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / "applications.csv"
            current = root / "MK-0001" / "applications.csv"
            current.parent.mkdir()
            records = ("timestamp,platform,status,url,company\n"
                       "2026-12-29,PRIVATE,submitted,https://example.invalid/PRIVATE,PRIVATE\n"
                       "2026-12-30,ats,submission_unknown,,PRIVATE\n")
            history.write_text(records + records.splitlines(keepends=True)[1])
            current.write_text(records)
            report = ledger_snapshot(history, root)
            self.assertNotIn("PRIVATE", json.dumps(report))
            self.assertNotIn("MK-0001", json.dumps(report))
            self.assertEqual(report["sharedUrls"], 1)
            self.assertEqual(report["candidates"]["totals"]["submissionUnknown"], 1)
            self.assertEqual(report["totals"]["submitted"], 2)
            self.assertEqual(report["history"]["totals"]["distinctUrls"], 1)
            current.write_text("timestamp,platform,status,url,company\n")
            with self.assertRaises(ValueError):
                ledger_snapshot(history, root)

    def test_static_build(self):
        snapshot = json.loads((WEB / "src/data/snapshot.json").read_text())
        errors = []
        dist = WEB / "dist"

        def serve(route):
            url = urlparse(route.request.url)
            if url.hostname == "report.invalid" and url.path.startswith("/mk-autoapply/"):
                file = dist / (url.path.removeprefix("/mk-autoapply/") or "index.html")
                if file.is_file() and file.resolve().is_relative_to(dist.resolve()):
                    return route.fulfill(path=file)
            if url.hostname not in ("fonts.googleapis.com", "fonts.gstatic.com"):
                errors.append(url.path)
            route.abort()

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.set_default_timeout(3000)
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.route("**/*", serve)
                for width in (1366, 390, 320):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.goto("https://report.invalid/mk-autoapply/")
                    page.get_by_text("v" + snapshot["version"], exact=True).wait_for()
                    for scope, label in (("history", "Operating"), ("candidates", "Candidates")):
                        count = snapshot[scope]["totals"]["submitted"]
                        page.get_by_role("button", name=f"{label} · {count:,}").click()
                        for tab in ("Overview", "Daily activity", "Platforms", "Methodology"):
                            page.get_by_role("button", name=tab, exact=True).click()
                            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                            text = page.locator("main").inner_text()
                            self.assertNotIn("undefined", text)
                            if tab in ("Daily activity", "Platforms"):
                                section = "daily" if tab == "Daily activity" else "platforms"
                                self.assertEqual(page.locator("tbody tr").count(), len(snapshot[scope][section]) + 1)
                                self.assertEqual(page.locator("tbody tr:last-child td:first-of-type").inner_text(), f"{count:,}")
                                self.assertTrue(page.get_by_text("Download totals").get_attribute("href").startswith("data:text/csv"))
                            if tab == "Overview":
                                page.get_by_role("button", name="See all days", exact=False).click()
                                self.assertTrue(page.locator("table").is_visible())
                self.assertFalse(errors)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
