import unittest
from unittest.mock import MagicMock, patch

from core.platforms.portal_handoff import apply_via_portal


class PortalHandoffSafetyTest(unittest.TestCase):
    def test_candidate_ledger_and_job_metadata_reach_indeed(self):
        page = self.page('https://smartapply.indeed.com/apply/fixture')
        with patch('core.platforms.portal_handoff.indeed_apply', return_value={'status': 'dry_run'}) as apply:
            apply_via_portal(page, page.url, 'simplyhired', {}, {}, csv_path='/tmp/candidate-ledger.csv', job_title='Engineer', company='Example', listing_url='https://www.simplyhired.com/job/fixture')
        self.assertEqual(apply.call_args.kwargs['csv_path'], '/tmp/candidate-ledger.csv')
        self.assertEqual(apply.call_args.kwargs['company'], 'Example')
        self.assertEqual(apply.call_args.kwargs['job_title'], 'Engineer')
    def page(self, url):
        page = MagicMock()
        page.url = url
        page.title.return_value = ''
        page.evaluate.return_value = ''
        return page

    def test_spoofed_host_is_not_accepted(self):
        page = self.page('https://www.simplyhired.com/job/1')
        target = self.page('https://indeed.com.evil.test/apply')
        with patch('core.platforms.portal_handoff.dismiss_cookie_consent'), patch('core.platforms.portal_handoff._click_apply', return_value=(True, 'Apply')), patch('core.platforms.portal_handoff._await_apply_tab', return_value=target), patch('core.platforms.portal_handoff.indeed_apply') as apply:
            result = apply_via_portal(page, page.url, 'simplyhired', {}, {})
        apply.assert_not_called()
        self.assertEqual(result['reason'], 'unavailable_offsite_ats')

    def test_direct_indeed_handoff_preserves_never_skip(self):
        page = self.page('https://smartapply.indeed.com/apply/1')
        with patch('core.platforms.portal_handoff.dismiss_cookie_consent'), patch('core.platforms.portal_handoff.indeed_apply', return_value={'status':'skipped'}) as apply:
            apply_via_portal(page, page.url, 'simplyhired', {}, {}, never_skip=True)
        self.assertIs(apply.call_args.kwargs['never_skip'], True)

    def test_ambiguous_post_submit_is_not_reported_as_skipped(self):
        page = self.page('https://www.simplyhired.com/job/1')
        target = self.page('https://smartapply.indeed.com/apply/1')
        with patch('core.platforms.portal_handoff.dismiss_cookie_consent'), patch('core.platforms.portal_handoff._click_apply', return_value=(True, 'Apply')), patch('core.platforms.portal_handoff._await_apply_tab', return_value=target), patch('core.platforms.portal_handoff.indeed_apply', return_value={'status':'skipped','reason':'modal_incomplete_after_submit'}):
            result = apply_via_portal(page, page.url, 'simplyhired', {}, {}, send=True)
        self.assertEqual(result['status'], 'submission_unknown')
