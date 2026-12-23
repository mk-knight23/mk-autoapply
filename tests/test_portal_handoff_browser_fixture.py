"""Controlled Chromium fixture: no external requests and no submit action."""
import os
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from core.platforms.portal_handoff import apply_via_portal


@unittest.skipUnless(os.getenv('MK_BROWSER_TESTS') == '1', 'opt-in Chromium fixture')
class PortalHandoffBrowserFixture(unittest.TestCase):
    def test_simplyhired_handoff_reaches_intercepted_indeed_in_dry_run(self):
        requests = []
        def intercept(route):
            url = route.request.url
            requests.append(url)
            if url == 'https://www.simplyhired.com/job/fixture':
                html = '<button onclick="location.href=\'https://smartapply.indeed.com/apply/fixture\'">One Touch Apply</button>'
            elif url == 'https://smartapply.indeed.com/apply/fixture':
                html = '<h1>Synthetic form</h1>'
            else:
                route.abort()
                return
            route.fulfill(status=200, content_type='text/html', body=html)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context()
                context.route('**/*', intercept)
                page = context.new_page()
                with patch('core.platforms.portal_handoff._await_apply_tab', return_value=page), patch('core.platforms.portal_handoff.indeed_apply', return_value={'status': 'dry_run'}) as driver:
                    result = apply_via_portal(page, 'https://www.simplyhired.com/job/fixture', 'simplyhired', {}, {}, send=False)
                self.assertEqual(result['status'], 'dry_run')
                self.assertEqual(driver.call_args.args[1], 'https://smartapply.indeed.com/apply/fixture')
                self.assertFalse(driver.call_args.kwargs['send'])
                self.assertEqual(requests, ['https://www.simplyhired.com/job/fixture', 'https://smartapply.indeed.com/apply/fixture'])
                context.close()
            finally:
                browser.close()
