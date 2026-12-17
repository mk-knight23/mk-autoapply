"""End-to-end browser test for the Playwright form-filling path (local fixture only).

CI installs Playwright's Chromium, so this exercises the real DOM loop — label
extraction, profile/bank resolution, native selects, radio fieldsets, checkbox
consent, and submit detection — without touching any live job board or session.
The test skips cleanly when no Playwright browser binary is available.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - playwright is pinned in requirements.txt
    sync_playwright = None

from core.common.form_filler import fill_form_fields, find_visible_submit_button

_FIXTURE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Fixture Application</title></head>
<body>
<form id="application-form">
  <div class="field"><label for="first_name">First Name *</label>
    <input id="first_name" name="first_name" type="text" required></div>
  <div class="field"><label for="last_name">Last Name *</label>
    <input id="last_name" name="last_name" type="text" required></div>
  <div class="field"><label for="email">Email *</label>
    <input id="email" name="email" type="email" required></div>
  <div class="field"><label for="phone">Phone</label>
    <input id="phone" name="phone" type="tel"></div>
  <div class="field"><label for="linkedin">LinkedIn Profile</label>
    <input id="linkedin" name="linkedin" type="url"></div>
  <div class="field"><label for="work_auth">Are you legally authorized to work in the United States?</label>
    <select id="work_auth" name="work_auth" required>
      <option value="">Select...</option><option>Yes</option><option>No</option>
    </select></div>
  <fieldset>
    <legend>Will you now or in the future require sponsorship for employment visa status?</legend>
    <label><input type="radio" name="sponsorship" value="Yes" required> Yes</label>
    <label><input type="radio" name="sponsorship" value="No"> No</label>
  </fieldset>
  <div class="field"><label for="years_python">How many years of experience do you have with Python?</label>
    <input id="years_python" name="years_python" type="number"></div>
  <div class="field"><label for="why_us">Why do you want to work here?</label>
    <textarea id="why_us" name="why_us"></textarea></div>
  <div class="field"><label for="resume">Resume</label>
    <input id="resume" name="resume" type="file" accept=".pdf"></div>
  <label><input type="checkbox" id="certify" name="certify" required>
    I certify that the information provided is true and complete</label>
  <button type="submit" id="submit-application">Submit Application</button>
</form>
<div id="thanks" style="display:none">Thank you for applying!</div>
<script>
document.getElementById('application-form').addEventListener('submit', function (event) {
  event.preventDefault();
  const data = {};
  for (const [key, value] of new FormData(event.target).entries()) { data[key] = value; }
  data['certify'] = document.getElementById('certify').checked;
  const resumeInput = document.getElementById('resume');
  data['resume'] = resumeInput.files && resumeInput.files[0] ? resumeInput.files[0].name : '';
  window.__submitted = data;
  event.target.style.display = 'none';
  document.getElementById('thanks').style.display = 'block';
});
</script>
</body></html>"""

_PROFILE = {
    "firstName": "Alex",
    "lastName": "Chen",
    "email": "alex.chen@example.com",
    "phone": "+1 555 0100",
    "linkedin": "https://www.linkedin.com/in/alexchen",
    "github": "https://github.com/alexchen",
    "yearsOfExperience": "3",
    "currentCompany": "Acme AI",
    "currentTitle": "AI Engineer",
    "city": "Pune",
    "country": "India",
}

_BANK = {
    "Are you legally authorized to work in the United States?": "No",
    "Will you now or in the future require sponsorship for employment visa status?": "Yes",
    "How many years of experience do you have with Python?": "3",
}


def _launch_browser(playwright):
    """Launch headless Chromium from the Playwright cache, falling back to system Chrome."""
    errors = []
    for kwargs in ({}, {"channel": "chrome"}):
        try:
            return playwright.chromium.launch(headless=True, **kwargs)
        except Exception as exc:  # browser binary/channel absent
            errors.append(str(exc).splitlines()[0][:120])
    return None, errors


@unittest.skipIf(sync_playwright is None, "playwright package not installed")
class TestEndToEndFormFill(unittest.TestCase):
    def test_fill_and_submit_local_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            resume = tmp_dir / "resume.pdf"
            resume.write_bytes(b"%PDF-1.4\n% fixture resume\n")
            profile = dict(_PROFILE, resumePath=str(resume))
            unknown_log = tmp_dir / "unknown_questions.json"

            with sync_playwright() as playwright:
                launched = _launch_browser(playwright)
                if isinstance(launched, tuple):
                    self.skipTest(f"No Playwright browser available: {launched[1]}")
                browser = launched
                try:
                    page = browser.new_page()
                    page.set_content(_FIXTURE, wait_until="load")
                    page.wait_for_timeout(100)

                    ok, filled, reason = fill_form_fields(
                        page, page, dict(_BANK), profile, answers_path=str(unknown_log)
                    )
                    self.assertTrue(ok, f"fill failed: {reason}")
                    self.assertGreaterEqual(filled, 6, f"expected 6+ fields filled, got {filled} ({reason})")

                    submit = find_visible_submit_button(page, ("button[type='submit']", "button:has-text('Submit')"))
                    self.assertIsNotNone(submit, "visible submit button not found")
                    submit.click()
                    page.wait_for_selector("#thanks", state="visible", timeout=3000)

                    submitted = page.evaluate("() => window.__submitted")
                    self.assertEqual(submitted["first_name"], "Alex")
                    self.assertEqual(submitted["last_name"], "Chen")
                    self.assertEqual(submitted["email"], "alex.chen@example.com")
                    self.assertEqual(submitted["work_auth"], "No")
                    self.assertEqual(submitted["sponsorship"], "Yes")
                    self.assertEqual(submitted["years_python"], "3")
                    self.assertTrue(submitted["why_us"].strip(), "essay question left empty")
                    self.assertEqual(submitted["resume"], "resume.pdf")
                    self.assertTrue(submitted["certify"])
                finally:
                    browser.close()


if __name__ == "__main__":
    unittest.main()
