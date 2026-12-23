import os
import unittest
from unittest.mock import patch
from playwright.sync_api import sync_playwright
from core.platforms.indeed.driver import apply_to_job


@unittest.skipUnless(os.getenv('MK_BROWSER_TESTS') == '1', 'opt-in Chromium fixture')
class PreSubmitGateTest(unittest.TestCase):
    def test_denied_or_error_callback_prevents_submit_click(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for callback in (lambda: False, lambda: 1 / 0):
                    ctx = browser.new_context()
                    ctx.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body='<form><input><button type="button" data-testid="submit-application" onclick="window.clicks=(window.clicks||0)+1">Submit application</button></form>'))
                    page = ctx.new_page()
                    with patch('core.platforms.indeed.driver._await_apply_tab', return_value=page), patch('core.platforms.indeed.driver._resolve_apply_root', return_value=page), patch('core.platforms.indeed.driver._fill_smartapply_step', return_value=(True, '')), patch('core.platforms.indeed.driver.company_guard_reason', return_value=''):
                        result = apply_to_job(page, 'https://smartapply.indeed.com/apply/fixture', {}, {}, send=True, max_steps=1, pre_submit_check=callback)
                    self.assertNotEqual(result['status'], 'submitted')
                    self.assertEqual(result['reason'], 'pre_submit_check_failed')
                    self.assertEqual(page.evaluate('window.clicks || 0'), 0)
                    ctx.close()
            finally:
                browser.close()
