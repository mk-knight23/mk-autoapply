"""Answer-coverage rule expansions from the 2026-12-28 wave-4 audit (form_filler.py)."""
from __future__ import annotations

import unittest

from core.common.form_filler import resolve_field_answer

PROFILE = {
    "candidateId": "MK-0001",
    "country": "India",
    "city": "Pune",
    "state": "Maharashtra",
    "degree": "B.Tech",
    "currentCompany": "Acme Corp",
    "expectedSalary": "$120,000",
    "github": "https://github.com/example",
    "noticePeriod": "30 days",
}
BANK = {
    "Are you comfortable working on a B2B contractor basis?": "Yes - via my registered entity",
    "Address": "Pune, Maharashtra, India",
}


class Wave4AnswerCoverageTest(unittest.TestCase):
    def test_expected_total_compensation_uses_salary(self):
        self.assertEqual(
            resolve_field_answer("What is your expected total compensation?", BANK, PROFILE),
            "$120,000",
        )

    def test_total_package_salary_uses_salary(self):
        self.assertEqual(
            resolve_field_answer("What is your expected salary (Total Package) in USD?", BANK, PROFILE),
            "$120,000",
        )

    def test_contractor_basis_uses_bank(self):
        self.assertEqual(
            resolve_field_answer("Are you willing to work on a contractor basis?", BANK, PROFILE),
            "Yes - via my registered entity",
        )

    def test_sanctioned_country_question_is_no(self):
        self.assertEqual(
            resolve_field_answer(
                "Are you a citizen or permanent resident of any of the following countries: "
                "Cuba, Iran, North Korea, Russia, Syria?",
                BANK,
                PROFILE,
            ),
            "No",
        )

    def test_worked_at_current_company_is_yes_else_no(self):
        self.assertEqual(resolve_field_answer("Have you ever worked at Acme Corp?", BANK, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Have you ever worked at Google?", BANK, PROFILE), "No")

    def test_most_recent_employer(self):
        self.assertEqual(
            resolve_field_answer("What is the name of your most recent employer?", BANK, PROFILE),
            "Acme Corp",
        )

    def test_if_yes_crime_followup(self):
        self.assertEqual(
            resolve_field_answer("If yes, list any crime you were charged with", BANK, PROFILE),
            "N/A",
        )

    def test_address_exact_label_uses_bank(self):
        self.assertEqual(resolve_field_answer("Address", BANK, PROFILE), "Pune, Maharashtra, India")

    def test_high_school_diploma_yes_with_degree(self):
        self.assertEqual(
            resolve_field_answer("Do you have a High School Diploma or GED?", BANK, PROFILE),
            "Yes",
        )

    def test_referred_by_is_no(self):
        self.assertEqual(resolve_field_answer("Have you been referred by an employee?", BANK, PROFILE), "No")

    def test_on_time_hire_consent_is_yes(self):
        self.assertEqual(
            resolve_field_answer(
                "I give On Time Hire consent to submit my application on my behalf", BANK, PROFILE
            ),
            "Yes",
        )

    def test_identity_verification_acknowledgement_is_yes(self):
        self.assertEqual(
            resolve_field_answer(
                "I acknowledge the identity verification notice and confirm the information is accurate",
                BANK,
                PROFILE,
            ),
            "Yes",
        )

    def test_show_us_how_you_build_returns_github(self):
        self.assertEqual(
            resolve_field_answer("Show us how you build — paste a public link to a repo", BANK, PROFILE),
            "https://github.com/example",
        )

    def test_label_cleanup_handles_markers(self):
        self.assertEqual(
            resolve_field_answer("Address * (required)", BANK, PROFILE),
            "Pune, Maharashtra, India",
        )

    def test_noise_long_sentence_returns_none(self):
        self.assertIsNone(
            resolve_field_answer(
                "Shield AI provides technology, services, and support to customers worldwide.",
                BANK,
                PROFILE,
            )
        )

    def test_overtime_willingness_yes_for_owner(self):
        self.assertEqual(resolve_field_answer("Will you work overtime if required?", BANK, PROFILE), "Yes")

    def test_reference_contacts_yes_for_owner(self):
        self.assertEqual(
            resolve_field_answer(
                "Are you comfortable providing contact information for three (3) references "
                "for applicable projects that meet the requirements?",
                BANK,
                PROFILE,
            ),
            "Yes",
        )

    def test_us_person_is_no_for_india_candidate(self):
        self.assertEqual(resolve_field_answer("Are you a U.S. Persons?", BANK, PROFILE), "No")

    def test_evening_schedule_yes_for_owner(self):
        self.assertEqual(
            resolve_field_answer(
                "This position may require you to work certain evenings (for marketing/events) "
                "and/or Saturdays. Can you work this schedule?",
                BANK,
                PROFILE,
            ),
            "Yes",
        )


if __name__ == "__main__":
    unittest.main()
