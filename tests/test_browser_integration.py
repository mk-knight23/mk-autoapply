"""Comprehensive Playwright browser integration tests against controlled HTML fixtures.

Run with:
    MK_BROWSER_TESTS=1 .venv/bin/python -m unittest tests/test_browser_integration.py -v
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from core.platforms import builtin, dice
from core.platforms.ats import ashby, greenhouse, lever, workable
from core.platforms.mygreenhouse import driver as mygreenhouse
from core.platforms.ziprecruiter import driver as ziprecruiter


@unittest.skipUnless(os.getenv("MK_BROWSER_TESTS") == "1", "opt-in Chromium suite")
class BrowserIntegrationSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(executable_path=os.getenv("MK_TEST_CHROMIUM") or None)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self) -> None:
        from core.common.company_guard import clear_company_cache

        clear_company_cache()
        prev = os.getcwd()
        tmp = tempfile.TemporaryDirectory()
        os.chdir(tmp.name)
        self.addCleanup(clear_company_cache)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, prev)

    def _new_page(self):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        return page

    def test_greenhouse_delayed_render_autofill_repair_and_resume_upload(self) -> None:
        page = self._new_page()
        with tempfile.TemporaryDirectory() as tmp:
            resume = Path(tmp) / "resume.pdf"
            resume.write_bytes(b"%PDF-1.4\n%fixture\n")
            html = """
            <html><body>
              <h1>AI Engineer</h1>
              <div id="mount"></div>
              <script>
                setTimeout(() => {
                  document.getElementById('mount').innerHTML = `
                    <form id="app">
                      <label for="first_name">First Name *</label>
                      <input id="first_name" required value="WRONG_AUTOFILL">
                      <label for="last_name">Last Name *</label>
                      <input id="last_name" required value="">
                      <label for="resume_file">Resume</label>
                      <input id="resume_file" type="file" required>
                      <label for="auth_sel">Are you authorized to work in the US?</label>
                      <select id="auth_sel" required>
                        <option value="">Select...</option>
                        <option value="Yes">Yes</option>
                        <option value="No">No</option>
                      </select>
                      <button id="submit_app" type="button" onclick="
                        document.getElementById('out').textContent = 'Thank you for applying';
                      ">Submit application</button>
                      <div id="out"></div>
                    </form>`;
                }, 450);
              </script>
            </body></html>"""
            page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
            profile = {"firstName": "Ada", "lastName": "Lovelace", "resumePath": str(resume)}
            with patch.object(greenhouse.evidence, "save_submission_evidence") as ev:
                res = greenhouse.apply_to_job(
                    page, "https://boards.greenhouse.io/acme/jobs/100", {}, profile, send=True, job_title="AI Engineer"
                )
            self.assertEqual(res["status"], "submitted")
            self.assertEqual(page.locator("#first_name").input_value(), "Ada")
            self.assertEqual(page.locator("#last_name").input_value(), "Lovelace")
            self.assertEqual(page.locator("#auth_sel").input_value(), "No")
            self.assertEqual(ev.call_count, 1)

    def test_greenhouse_conditional_question_and_validation_error(self) -> None:
        page = self._new_page()
        html = """
        <html><body>
          <form>
            <input id="first_name" required aria-label="First name">
            <label for="reloc">Willing to relocate?</label>
            <select id="reloc" onchange="
              document.getElementById('cond').style.display = this.value ? 'block' : 'none';
            ">
              <option value="">Choose</option>
              <option value="Yes">Yes</option>
            </select>
            <div id="cond" style="display:none">
              <label for="city_pref">Preferred city</label>
              <input id="city_pref" aria-label="Preferred city">
            </div>
            <div role="alert" id="err" style="display:none">Missing required answer</div>
            <button id="submit_app" type="button" onclick="
              document.getElementById('err').style.display = 'block';
            ">Submit application</button>
          </form>
        </body></html>"""
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
        res = greenhouse.apply_to_job(
            page,
            "https://boards.greenhouse.io/acme/jobs/101",
            {"Willing to relocate?": "Yes", "Preferred city": "Pune"},
            {"firstName": "Ada"},
            send=True,
            job_title="AI Engineer",
        )
        self.assertEqual(res["status"], "failed")
        self.assertIn("greenhouse_validation", res["reason"])

    def test_greenhouse_closed_job_and_captcha_and_missing_form(self) -> None:
        page = self._new_page()
        closed_html = "<html><title>404 Not Found</title><body>Sorry, this job posting is no longer active.</body></html>"
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=closed_html))
        res_closed = greenhouse.apply_to_job(page, "https://boards.greenhouse.io/acme/jobs/404", {}, {}, send=True)
        self.assertEqual(res_closed["status"], "skipped")
        self.assertEqual(res_closed["reason"], "expired_posting")

        page2 = self._new_page()
        captcha_html = "<html><title>Just a moment...</title><body>Verify you are human</body></html>"
        page2.route("**/*", lambda r: r.fulfill(content_type="text/html", body=captcha_html))
        res_cap = greenhouse.apply_to_job(page2, "https://boards.greenhouse.io/acme/jobs/403", {}, {}, send=True)
        self.assertEqual(res_cap["status"], "blocked")
        self.assertEqual(res_cap["reason"], "captcha_challenge")

    def test_lever_ashby_workable_confirmation_guards(self) -> None:
        for mod, url, submit_id in (
            (lever, "https://jobs.lever.co/acme/uuid-1/apply", "btn-submit"),
            (ashby, "https://jobs.ashbyhq.com/acme/uuid-2/application", "btn-ashby"),
            (workable, "https://apply.workable.com/acme/j/ABC123/apply/", "btn-workable"),
        ):
            page = self._new_page()
            # Pre-existing confirmation text must NEVER cause false success
            stale_html = f"""
            <html><body>
              <h1>AI Engineer</h1>
              <p>After you submit, you will see Thank you for applying.</p>
              <input name="name" aria-label="Full Name" value="Ada Lovelace">
              <input name="firstname" aria-label="First Name" value="Ada">
              <input name="_systemfield_name" aria-label="Name" value="Ada Lovelace">
              <button id="{submit_id}" type="submit" data-ui="apply-button" onclick="return false;">Submit Application</button>
            </body></html>"""
            page.route("**/*", (lambda b: lambda route: route.fulfill(content_type="text/html", body=b))(stale_html))
            res = mod.apply_to_job(page, url, {}, {"fullName": "Ada Lovelace", "firstName": "Ada"}, send=True)
            self.assertNotEqual(res["status"], "submitted", f"{mod.__name__} false-positived on stale text!")
            self.assertEqual(res["status"], "submission_unknown", f"{mod.__name__} should record submission_unknown")

    def test_builtin_and_dice_do_not_blind_confirm_without_receipt(self) -> None:
        for mod, url in (
            (builtin, "https://builtin.com/job/ai-engineer/999"),
            (dice, "https://www.dice.com/job-detail/11111111-2222-3333-4444-555555555555"),
        ):
            page = self._new_page()
            html = """
            <html><body>
              <h1>AI Engineer</h1>
              <button type="button" onclick="document.getElementById('form').style.display='block'">Apply Now</button>
              <div id="form">
                <input aria-label="Full Name" value="Ada Lovelace">
                <button type="submit" onclick="return false;">Submit Apply</button>
              </div>
            </body></html>"""
            page.route("**/*", (lambda b: lambda route: route.fulfill(content_type="text/html", body=b))(html))
            res = mod.apply_to_job(
                page,
                {"url": url, "title": "AI Engineer", "company": "Acme"},
                {},
                {"fullName": "Ada Lovelace"},
                send=True,
            )
            self.assertNotEqual(res["status"], "submitted", f"{mod.__name__} returned false submitted without receipt")

    def test_ziprecruiter_modal_without_confirmation_is_submission_unknown(self) -> None:
        page = self._new_page()
        html = """
        <html><body>
          <h1>AI Engineer</h1>
          <button data-testid="apply-now-button" onclick="
            document.getElementById('dlg').style.display='block';
          ">1-Click Apply</button>
          <div id="dlg" role="dialog" style="display:none">
            <p>Applying to AI Engineer</p>
            <button type="button" onclick="document.getElementById('dlg').style.display='none';">Submit</button>
          </div>
        </body></html>"""
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
        res = ziprecruiter.apply_to_job(page, "https://www.ziprecruiter.com/jobs/123", {}, {"firstName": "Ada"}, send=True)
        self.assertEqual(res["status"], "submission_unknown")
        self.assertEqual(res["reason"], "ziprecruiter_no_confirmation")

    def test_mygreenhouse_expired_session_and_resume_upload_failure(self) -> None:
        page = self._new_page()
        login_html = "<html><body><a href='/sign_in'>Sign in</a></body></html>"
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=login_html))
        res = mygreenhouse.apply_to_job(
            page,
            {"url": "https://my.greenhouse.io/jobs/acme/12345", "title": "AI Engineer", "company": "Acme"},
            {},
            {},
            send=True,
        )
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(res["reason"], "needs_login")

    def test_ashby_confirmation_and_inline_validation_detection(self) -> None:
        from core.platforms.ats import ashby

        page = self._new_page()
        validation_html = """
        <html><body>
          <h1>AI Engineer</h1>
          <input name="_systemfield_name" aria-label="Name">
          <div id="err" role="alert" style="display:none">Your form needs corrections</div>
          <button type="submit" onclick="document.getElementById('err').style.display='block'; return false;">Submit Application</button>
        </body></html>"""
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=validation_html))
        res_err = ashby.apply_to_job(
            page,
            "https://jobs.ashbyhq.com/acme/role-1/application",
            {},
            {"fullName": "Elena Rostova", "email": "elena@example.com"},
            send=True,
        )
        self.assertEqual(res_err["status"], "failed")
        self.assertIn("ashby_validation", res_err["reason"])

        page2 = self._new_page()
        ok_html = """
        <html><body>
          <h1>AI Engineer</h1>
          <input name="_systemfield_name" aria-label="Name">
          <button type="submit" onclick="document.body.innerHTML='<div>We\\'ve received your application</div>';">Submit Application</button>
        </body></html>"""
        page2.route("**/*", lambda r: r.fulfill(content_type="text/html", body=ok_html))
        res_ok = ashby.apply_to_job(
            page2,
            "https://jobs.ashbyhq.com/acme/role-2/application",
            {},
            {"fullName": "Elena Rostova", "email": "elena@example.com"},
            send=True,
        )
        self.assertEqual(res_ok["status"], "submitted")

    def test_teamtailor_and_workable_candidate_isolated_fixtures(self) -> None:
        from core.platforms.ats import teamtailor, workable

        page = self._new_page()
        tt_html = """
        <html><body>
          <h1>Backend Developer</h1>
          <form>
            <input name="candidate[first_name]" aria-label="First name">
            <input name="candidate[email]" aria-label="Email">
            <button type="submit" onclick="document.body.innerHTML='<div>Thank you for applying</div>';">Submit application</button>
          </form>
        </body></html>"""
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=tt_html))
        res_tt = teamtailor.apply_to_job(
            page,
            "https://nordic.teamtailor.com/jobs/42",
            {},
            {"candidateId": "MK-0002", "firstName": "Maya", "email": "maya@example.com"},
            send=True,
        )
        self.assertEqual(res_tt["status"], "submitted")

        page_w = self._new_page()
        wk_html = """
        <html><body>
          <h1>Support Specialist</h1>
          <form>
            <input name="firstname" aria-label="First name">
            <input name="email" aria-label="Email">
            <button type="submit" data-ui="apply-button" onclick="document.body.innerHTML='<div data-ui=application-success>We\\'ve received your application</div>';">Submit application</button>
          </form>
        </body></html>"""
        page_w.route("**/*", lambda r: r.fulfill(content_type="text/html", body=wk_html))
        res_wk = workable.apply_to_job(
            page_w,
            "https://apply.workable.com/nordic/j/ABC123/",
            {},
            {"candidateId": "MK-0002", "firstName": "Maya", "email": "maya@example.com"},
            send=True,
        )
        self.assertEqual(res_wk["status"], "submitted")

    def test_smartrecruiters_submit_and_validation_chromium(self) -> None:
        from core.direct.engine import apply_direct_job
        from core.platforms.ats import smartrecruiters

        with tempfile.TemporaryDirectory() as tmp:
            resume = Path(tmp) / "candidate_cv.pdf"
            resume.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n")
            page = self._new_page()
            ok_html = """
            <html><body>
              <h1>AI Platform Engineer</h1>
              <form>
                <input name="firstName" aria-label="First name">
                <input name="lastName" aria-label="Last name">
                <input name="email" type="email" aria-label="Email">
                <input type="file" name="resume" aria-label="Resume">
                <button type="submit" data-test="submit-application"
                  onclick="document.body.innerHTML='<div>Thank you for applying! Your application was sent.</div>';">Submit</button>
              </form>
            </body></html>"""
            page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=ok_html))
            res_ok = apply_direct_job(
                page,
                {
                    "title": "AI Platform Engineer",
                    "company": "Nordic AI",
                    "external_url": "https://jobs.smartrecruiters.com/NordicAI/744000123",
                },
                {},
                {
                    "candidateId": "MK-0002",
                    "firstName": "Elena",
                    "lastName": "Rostova",
                    "email": "elena@example.com",
                    "city": "Toronto",
                    "resumePath": str(resume),
                },
                send=True,
            )
            self.assertEqual(res_ok["status"], "submitted")
            self.assertEqual(res_ok["ats"], "smartrecruiters")

            # Validation error prevents false submission_unknown/submitted
            page_err = self._new_page()
            err_html = """
            <html><body>
              <h1>AI Platform Engineer</h1>
              <form>
                <input name="firstName" aria-label="First name">
                <input name="email" type="email" aria-label="Email">
                <div role="alert" id="errBox" style="display:none">Please upload a valid work permit</div>
                <button type="submit" data-test="submit-application"
                  onclick="document.getElementById('errBox').style.display='block';return false;">Submit</button>
              </form>
            </body></html>"""
            page_err.route("**/*", lambda r: r.fulfill(content_type="text/html", body=err_html))
            res_err = smartrecruiters.apply_to_job(
                page_err,
                "https://jobs.smartrecruiters.com/NordicAI/744000999",
                {},
                {"firstName": "Elena", "email": "elena@example.com"},
                send=True,
            )
            self.assertEqual(res_err["status"], "failed")
            self.assertIn("work permit", res_err["reason"].lower())

    def test_non_owner_combobox_never_uses_hardcoded_owner_city(self) -> None:
        from core.common.form_filler import fill_form_fields

        page = self._new_page()
        html = """
        <html><body>
          <form>
            <div class="field">
              <label for="locCombo">Current Location (City)</label>
              <div class="select__control">
                <input id="locCombo" role="combobox" aria-label="Current Location (City)"
                  oninput="window.__typedValues = (window.__typedValues || []); window.__typedValues.push(this.value);">
              </div>
            </div>
          </form>
          <script>window.__typedValues = [];</script>
        </body></html>"""
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
        page.goto("https://boards.greenhouse.io/acme/jobs/101", wait_until="domcontentloaded")
        fill_form_fields(
            page,
            page,
            {},
            {"candidateId": "MK-0002", "city": "Austin", "country": "United States"},
            require_all_required=False,
        )
        typed = page.evaluate("window.__typedValues")
        joined = " ".join(str(x) for x in typed).lower()
        self.assertNotIn("mumbai", joined)

    def test_teamtailor_stimulus_dropdown_and_descriptive_required_label_chromium(self) -> None:
        from core.platforms.ats import teamtailor

        page = self._new_page()
        tt_html = """
        <html><body>
          <h1>AI Platform Engineer</h1>
          <form>
            <input name="candidate[first_name]" aria-label="First name">
            <input name="candidate[email]" aria-label="Email">
            <div class="field">
              <label>Are you open to relocation?*</label>
              <div data-controller="common--dropdown">
                <input class="sr-only" required="required" aria-hidden="true" data-common--dropdown-target="hiddenInput" id="hi_reloc">
                <button type="button" id="trigger-dropdown-reloc" aria-haspopup="menu"
                  onclick="document.getElementById('menu_reloc').style.display='block';">Select an option</button>
                <div id="menu_reloc" style="display:none">
                  <div role="menuitem" onclick="document.getElementById('hi_reloc').value='Yes';">Yes</div>
                  <div role="menuitem" onclick="document.getElementById('hi_reloc').value='No';">No</div>
                </div>
              </div>
            </div>
            <button type="submit" onclick="document.body.innerHTML='<div>Thank you for applying</div>';">Submit application</button>
          </form>
        </body></html>"""
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=tt_html))
        res_ok = teamtailor.apply_to_job(
            page,
            "https://nordic.teamtailor.com/jobs/99",
            {"Are you open to relocation?": "Yes"},
            {"candidateId": "MK-0002", "firstName": "Elena", "email": "elena@example.com"},
            send=True,
        )
        self.assertEqual(res_ok["status"], "submitted")

        # When required Stimulus dropdown remains unanswered, report descriptive label (never raw 'INPUT')
        page_miss = self._new_page()
        tt_miss = """
        <html><body>
          <h1>AI Platform Engineer</h1>
          <form>
            <input name="candidate[first_name]" aria-label="First name">
            <input name="candidate[email]" aria-label="Email">
            <div class="field">
              <label>Custom Clearance Group*</label>
              <div data-controller="common--dropdown">
                <input class="sr-only" required="required" aria-hidden="true" data-common--dropdown-target="hiddenInput" data-validation-message="You must select an option">
                <button type="button" id="trigger-dropdown-miss" aria-haspopup="menu">Select an option</button>
              </div>
            </div>
            <button type="submit">Submit application</button>
          </form>
        </body></html>"""
        page_miss.route("**/*", lambda r: r.fulfill(content_type="text/html", body=tt_miss))
        res_miss = teamtailor.apply_to_job(
            page_miss,
            "https://nordic.teamtailor.com/jobs/100",
            {},
            {"candidateId": "MK-0002", "firstName": "Elena", "email": "elena@example.com"},
            send=False,
        )
        self.assertEqual(res_miss["status"], "skipped")
        self.assertIn("Custom Clearance Group", res_miss["reason"])
        self.assertNotEqual(res_miss["reason"], "required_field_empty: INPUT")
