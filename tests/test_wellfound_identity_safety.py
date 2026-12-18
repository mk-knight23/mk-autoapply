import unittest
from core.platforms.wellfound.driver import _wellfound_builtin_fallback


class WellfoundIdentitySafetyTests(unittest.TestCase):
    def test_missing_identity_never_supplies_owner_biography(self):
        self.assertIsNone(_wellfound_builtin_fallback('Pick one thing you built with Claude', {}))

    def test_missing_profile_never_reads_owner_phone(self):
        from unittest.mock import patch
        with patch('pathlib.Path.read_text', return_value='{"phone":"private"}'):
            self.assertIsNone(_wellfound_builtin_fallback('Phone Number'))

class WellfoundScreeningFactsTests(unittest.TestCase):
    def test_location_and_sponsorship_do_not_establish_work_authorization(self):
        question = 'Are you legally permitted to work in Canada?'
        self.assertIsNone(_wellfound_builtin_fallback(question, {'country': 'Canada'}))
        self.assertIsNone(_wellfound_builtin_fallback(question, {'requiresSponsorship': True}))

    def test_referral_requires_explicit_answer(self):
        self.assertIsNone(_wellfound_builtin_fallback('Were you referred?', {}))
        self.assertEqual(_wellfound_builtin_fallback('Were you referred?', {'referred': True}), 'Yes')
        self.assertEqual(_wellfound_builtin_fallback('Were you referred?', {'referred': False}), 'No')

    def test_us_authorization_accepts_only_explicit_boolean(self):
        q = 'Are you legally authorized to work in the United States?'
        self.assertEqual(_wellfound_builtin_fallback(q, {'usAuthorized': True}), 'Yes')
        self.assertEqual(_wellfound_builtin_fallback(q, {'usAuthorized': False}), 'No')
        self.assertIsNone(_wellfound_builtin_fallback(q, {'usAuthorized': 'yes'}))
