import unittest
from core.platforms.indeed.driver import _pick_auth_option, _pick_protected_option


class AuthorizationOptionSafetyTest(unittest.TestCase):
    def test_generic_yes_never_selects_additional_legal_claims(self):
        for choice in ('Citizen or Permanent Resident', 'Yes, without sponsorship', 'Unrestricted right to work', 'Indefinite authorization', 'I am authorized to work'):
            with self.subTest(choice=choice):
                self.assertIsNone(_pick_auth_option([choice, 'No'], 'Yes'))

    def test_generic_yes_can_select_exact_yes(self):
        self.assertEqual(_pick_auth_option(['No', 'Yes'], 'Yes'), 'Yes')

    def test_protected_questions_require_exact_approved_answer(self):
        choices = ['Yes, without sponsorship', 'Citizen or Permanent Resident', 'No']
        self.assertIsNone(_pick_protected_option(choices, 'Yes'))
        self.assertIsNone(_pick_protected_option(choices, 'Citizen'))
        self.assertEqual(_pick_protected_option(choices, 'Citizen or Permanent Resident'), choices[1])

class CountryDoesNotEstablishLegalStatusTest(unittest.TestCase):
    def test_country_does_not_infer_authorization_or_sponsorship(self):
        from types import SimpleNamespace
        from core.platforms.indeed.driver import _authorization_policy, _is_home_country_sponsorship_no
        page = SimpleNamespace(url='https://in.indeed.com/viewjob?jk=fixture')
        profile = {'country': 'India'}
        self.assertIsNone(_authorization_policy('Are you legally authorized to work in India?', page, profile))
        self.assertFalse(_is_home_country_sponsorship_no('Will you require sponsorship in India?', page, profile))

    def test_protected_answers_require_exact_answer_bank_question(self):
        from core.platforms.indeed.driver import _explicit_legal_answer
        question = 'Are you legally authorized to work in India?'
        self.assertIsNone(_explicit_legal_answer(question, {}))
        self.assertIsNone(_explicit_legal_answer(question, {'Are you legally authorized to work in the US?': 'Yes'}))
        self.assertEqual(_explicit_legal_answer(question, {question: 'No'}), 'No')
