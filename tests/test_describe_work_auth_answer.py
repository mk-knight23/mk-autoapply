"""A "describe your right to work" prompt must not be answered with a bare Yes/No.

MK-0002 2026-12-29: "Please describe your current legal right to work in the country where
this role is based. If you would require sponsorship or additional work authorization,
please specify." resolved to "Yes" — the sponsorship branch matched the trailing sentence —
which is the wrong kind of answer for a free-text field. A descriptive work-authorisation
prompt now returns the candidate's own grounded statement; yes/no sponsorship questions
keep their existing answers.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common import form_filler

_PROFILE = {
    "candidateId": "MK-0002",
    "country": "India",
    "authorizedCountries": ["India"],
    "requiresSponsorship": True,
    "usAuthorized": False,
}

_DESCRIBE_Q = (
    "Please describe your current legal right to work in the country where this role is "
    "based. If you would require sponsorship or additional work authorization, please specify."
)


class DescribeWorkAuthorizationTest(unittest.TestCase):
    def test_descriptive_prompt_returns_grounded_statement(self) -> None:
        self.assertEqual(
            form_filler._resolve_field_answer(_DESCRIBE_Q, {}, _PROFILE),
            "Authorized to work in India; I would require visa sponsorship for roles based outside India.",
        )

    def test_yes_no_sponsorship_question_still_answers_yes(self) -> None:
        self.assertEqual(
            form_filler._resolve_field_answer(
                "Will you now or in the future require sponsorship for employment visa status?",
                {"Will you now or in the future require sponsorship for employment visa status?": "Yes"},
                _PROFILE,
            ),
            "Yes",
        )
        self.assertEqual(
            form_filler._resolve_field_answer("Do you require visa sponsorship?", {"Do you require visa sponsorship?": "Yes"}, _PROFILE),
            "Yes",
        )

    def test_no_sponsorship_needed_omits_the_visa_tail(self) -> None:
        prof = dict(_PROFILE, requiresSponsorship=False, country="India")
        self.assertEqual(
            form_filler._resolve_field_answer(_DESCRIBE_Q, {}, prof),
            "Authorized to work in India.",
        )

    def test_descriptive_prompt_without_country_stays_unanswered(self) -> None:
        prof = {"candidateId": "MK-0002", "requiresSponsorship": True}
        self.assertIsNone(form_filler._resolve_field_answer(_DESCRIBE_Q, {}, prof))


if __name__ == "__main__":
    unittest.main()
