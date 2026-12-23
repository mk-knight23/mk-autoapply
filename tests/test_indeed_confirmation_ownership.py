import os
import unittest
from playwright.sync_api import sync_playwright
from core.platforms.indeed.driver import _await_apply_tab, _is_submitted_anywhere


@unittest.skipUnless(os.getenv('MK_BROWSER_TESTS') == '1', 'opt-in Chromium fixture')
class ConfirmationOwnershipTest(unittest.TestCase):
    def test_unrelated_wizard_is_not_selected(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                ctx = browser.new_context()
                ctx.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body='<form><input></form>'))
                page = ctx.new_page()
                page.goto('https://www.simplyhired.com/job/fixture')
                unrelated = ctx.new_page()
                unrelated.goto('https://smartapply.indeed.com/apply/unrelated')
                before = set(ctx.pages)
                self.assertIs(_await_apply_tab(page, timeout_s=0.2, preexisting_pages=before), page)
                with page.expect_popup() as pop:
                    page.evaluate("window.open('https://smartapply.indeed.com/apply/owned')")
                owned = pop.value
                owned.wait_for_load_state()
                self.assertEqual(_await_apply_tab(page, timeout_s=1, preexisting_pages=before), owned)
                ctx.close()
            finally:
                browser.close()

    def test_unrelated_confirmation_ignored_and_owned_popup_accepted(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                ctx = browser.new_context()
                ctx.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body='<h1>Synthetic</h1>'))
                page = ctx.new_page()
                page.goto('https://smartapply.indeed.com/apply/fixture')
                unrelated = ctx.new_page()
                unrelated.goto('https://smartapply.indeed.com/post-apply')
                before = set(ctx.pages)
                self.assertFalse(_is_submitted_anywhere(page, preexisting_pages=before))
                concurrent = ctx.new_page()
                concurrent.goto('https://smartapply.indeed.com/application-submitted')
                self.assertFalse(_is_submitted_anywhere(page, preexisting_pages=before))
                with page.expect_popup() as pop:
                    page.evaluate("window.open('https://smartapply.indeed.com/application-submitted')")
                popup = pop.value
                popup.wait_for_load_state()
                self.assertTrue(_is_submitted_anywhere(page, preexisting_pages=before))
                ctx.close()
            finally:
                browser.close()
