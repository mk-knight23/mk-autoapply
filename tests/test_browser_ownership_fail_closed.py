import unittest
from unittest.mock import patch

from core.common.browser import verify_cdp_profile_ownership


class BrowserOwnershipTests(unittest.TestCase):
    def test_unavailable_process_inventory_fails_closed(self):
        with patch('core.common.browser.subprocess.check_output', side_effect=OSError('unavailable')):
            self.assertFalse(verify_cdp_profile_ownership(9333, '/tmp/profile')[0])

    def test_missing_matching_process_fails_closed(self):
        with patch('core.common.browser.subprocess.check_output', return_value='unrelated process\n'):
            self.assertFalse(verify_cdp_profile_ownership(9333, '/tmp/profile')[0])

    def test_missing_profile_flag_fails_closed(self):
        with patch('core.common.browser.subprocess.check_output', return_value='chrome --remote-debugging-port=9333\n'):
            self.assertFalse(verify_cdp_profile_ownership(9333, '/tmp/profile')[0])

    def test_exact_port_and_profile_with_spaces(self):
        output = 'chrome --user-data-dir=/tmp/my profile --remote-debugging-port=9333 --other\n'
        with patch('core.common.browser.subprocess.check_output', return_value=output):
            self.assertTrue(verify_cdp_profile_ownership(9333, '/tmp/my profile')[0])
            self.assertFalse(verify_cdp_profile_ownership(933, '/tmp/my profile')[0])
