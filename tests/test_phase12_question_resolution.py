"""Regression tests for MK-0002 question-resolution defects fixed 2026-12-30 (phase 12).

Covers:
- fuzzy match must not map "experience with <unknown tech>" to a different tech's Yes answer
- "have you worked with <tech>" is a skill question, not a prior-employer question
- "have you worked for <current employer>" matches the employer short name
- current CTC / base salary must never resolve to expected salary
- "have you used / worked with <verified tech>" resolves to the verified tech answer
- unknown education months are not invented for managed (non-owner) candidates
- onsite/hybrid willingness is answered from stored preferences, not assumed No
- preferred work location returns the stored preferred location
- the required-field JS does not borrow a sibling card's label
"""
from __future__ import annotations

import unittest

from core.common import answers as A
from core.common.form_filler import resolve_field_answer

PROFILE = {
    "candidateId": "MK-0002",
    "fullName": "Test Candidate",
    "firstName": "Test",
    "lastName": "Candidate",
    "email": "test@example.com",
    "phone": "+910000000000",
    "country": "India",
    "state": "Maharashtra",
    "city": "Pune",
    "preferredLocation": "Pune, India",
    "preferredLocations": ["Pune, India", "Remote - India", "Other Indian cities for exceptional opportunities"],
    "onsitePreference": "acceptable_open",
    "hybridPreference": "acceptable",
    "willingToRelocate": True,
    "currentCompany": "Cognizant Technology Solutions",
    "degree": "Bachelor of Engineering",
    "yearsOfExperience": 4,
    "education": [
        {"degree": "Bachelor of Engineering", "start": "2017", "end": "2020", "datesConfirmed": True},
        {"degree": "Diploma", "start": None, "end": None, "datesConfirmed": False},
    ],
}

BANK = {
    "Do you have experience with Python?": "Yes",
    "Do you have experience with Azure Data Factory?": "Yes",
    "Do you have experience with PySpark?": "Yes",
    "Do you have experience using DBT?": "No",
    "Do you have experience with ETL/ELT pipelines?": "Yes",
    "What is your expected salary?": "1500000",
    "What is your most recent base salary?": "800000",
    "Current CTC": "800000",
    "What is your current CTC?": "800000",
    "What is your current salary?": "800000",
    "Current Salary": "800000",
    "Years of experience with Databricks": "3",
    "Years of experience with Azure Databricks": "3",
    "Years of experience with Azure Data Factory": "3",
    "Years of experience with PySpark": "3",
    "Years of experience with Python": "3",
    "Years of experience with SQL": "3",
    "Years of experience in Data Engineering": "3",
    "How many years of experience?": "4",
    "How many years of experience do you have?": "4",
    "How many years of professional experience do you have?": "4",
    "Data Consent": "Yes",
    "Do you agree to the privacy policy and terms of service?": "Yes",
    "What is your time zone?": "Asia/Kolkata (IST, UTC+05:30)",
    "Are you at least 18 years of age?": "Yes",
    "Are you over the age of 18?": "Yes",
    "Are you currently working?": "Yes",
    "Willingness to relocate": "Yes",
    "What is your total experience?": "4",
}


def resolve(q: str):
    return resolve_field_answer(q, BANK, PROFILE, company="Acme", job_title="Data Engineer")


class FuzzyObjectGuardTest(unittest.TestCase):
    def test_unknown_tech_is_not_answered_yes_from_fuzzy(self):
        self.assertIsNone(A.lookup("Do you have experience with Java?", BANK, profile=PROFILE))
        self.assertIsNone(resolve("Do you have experience with Java?"))
        self.assertIsNone(resolve("Do you have experience with Foobar?"))

    def test_known_tech_still_resolves(self):
        self.assertEqual(resolve("Do you have experience with Python?"), "Yes")
        self.assertEqual(resolve("Do you have experience with Azure Data Factory?"), "Yes")

    def test_unknown_tech_question_not_fuzzy_matched_to_dbt_no(self):
        self.assertIsNone(A.lookup("Do you have experience with Kubernetes?", BANK, profile=PROFILE))


class WorkedWithAndEmployerTest(unittest.TestCase):
    def test_worked_with_tech_is_a_skill_question(self):
        self.assertEqual(resolve("Have you worked with Azure Data Factory?"), "Yes")
        self.assertIsNone(resolve("Have you worked with Java?"))

    def test_worked_for_current_employer_short_name(self):
        self.assertEqual(resolve("Have you ever worked for Cognizant?"), "Yes")

    def test_worked_at_other_employer_is_no(self):
        self.assertEqual(resolve("Have you worked at Google before?"), "No")

    def test_employed_by_current_employer_is_yes(self):
        self.assertEqual(resolve("Have you ever been employed by Cognizant Technology Solutions?"), "Yes")
        self.assertEqual(resolve("Have you previously been employed by Cognizant?"), "Yes")

    def test_employed_by_other_company_is_no_not_city(self):
        self.assertEqual(
            resolve("Have you previously been employed by, or have engaged with Tide in any capacity? (Full time, part time, contractor)*"),
            "No",
        )
        self.assertEqual(resolve("Have you ever been employed by Google?"), "No")


class ReferralAndTimezoneAndSanctionsTest(unittest.TestCase):
    def test_referral_question_is_no_not_candidate_email(self):
        self.assertEqual(
            resolve("Were you referred to this role by a current Capco Employee? If yes, please confirm the employee’s Capco email address.*"),
            "No",
        )

    def test_pt_timezone_availability_not_answered_with_home_timezone(self):
        self.assertIsNone(resolve("Are you willing to work US PT timezone mornings from 8 am - 12pm?*"))

    def test_plain_timezone_question_still_answers(self):
        self.assertIn("Kolkata", str(resolve("What is your timezone?")))

    def test_sanctioned_country_location_and_residency_are_no(self):
        self.assertEqual(
            resolve("Are you located in one of the following countries or regions: Belarus, Cuba, Iran, North Korea (DPRK), Syria, or Russia*"),
            "No",
        )
        self.assertEqual(
            resolve("Is your most recent legal permanent residency in one of the following countries: Cuba, Iran, North Korea (DPRK), or Syria?*"),
            "No",
        )
        self.assertEqual(resolve("Are you a resident of any these countries?*"), "No")

    def test_basic_status_questions(self):
        self.assertEqual(resolve("Are you over the age of 18?"), "Yes")
        self.assertEqual(resolve("Are you currently working?*"), "Yes")
        self.assertEqual(resolve("Willingness to relocate"), "Yes")
        self.assertEqual(resolve("What is your total experience?*"), "4")



class CompensationRuleTest(unittest.TestCase):
    def test_current_ctc_not_expected(self):
        self.assertEqual(resolve("What is your current CTC?"), "800000")
        self.assertEqual(resolve("Current CTC"), "800000")
        self.assertEqual(resolve("What is your current CTC? (Split it in Fixed + variable + stocks)"), "800000")

    def test_current_base_salary(self):
        self.assertEqual(resolve("Current Base /Fixed Salary"), "800000")

    def test_expected_salary_unchanged(self):
        self.assertEqual(resolve("What is your expected salary?"), "1500000")
        self.assertEqual(resolve("What is your current salary expectation?"), "1500000")


class ExperienceYearsTest(unittest.TestCase):
    def test_databricks_years(self):
        self.assertEqual(resolve("Years of hands-on Databricks production experience?*"), "3")

    def test_used_tech_intent(self):
        self.assertEqual(resolve("Have you used PySpark in production?"), "Yes")
        self.assertEqual(resolve("Have you used dbt?"), "No")

    def test_designing_pipelines(self):
        self.assertEqual(resolve("Experience designing and maintaining production-grade data pipelines?*"), "Yes")


class MonthAndLocationTest(unittest.TestCase):
    def test_unknown_month_not_invented_for_managed_candidate(self):
        self.assertIsNone(resolve("Start date month*"))
        self.assertIsNone(resolve("End date month*"))

    def test_onsite_willingness_from_preferences(self):
        self.assertEqual(resolve("Are you willing to work onsite in Bengaluru?"), "Yes")
        self.assertEqual(resolve("Are you comfortable working in a hybrid model?"), "Yes")
        self.assertEqual(resolve("Job location, Bangalore (Onsite). Kindly apply if that works?"), "Yes")

    def test_preferred_work_location(self):
        self.assertTrue(str(resolve("What is your preferred work location?*")).startswith("Pune"))

    def test_missing_notice_period_is_not_guessed(self):
        self.assertIsNone(resolve("What is your current notice period?"))

    def test_start_date_month_and_year_not_captured_by_availability_rule(self):
        """A structured date widget is never an availability question, even when the
        availability key exists in the bank (it used to return the notice-period text)."""
        bank = dict(BANK)
        bank["When can you start?"] = "To be confirmed; exact notice period pending"
        bank["What is the earliest date you can join us?"] = "To be confirmed; exact notice period pending"
        for q in ("Start date month*", "End date month*", "Start date year*"):
            self.assertIsNone(resolve_field_answer(q, bank, PROFILE, company="Acme", job_title="Data Engineer"), q)
        # the availability question itself still resolves
        self.assertEqual(
            resolve_field_answer("When can you start?", bank, PROFILE, company="Acme", job_title="Data Engineer"),
            "To be confirmed; exact notice period pending",
        )


class RequiredFieldLabelJsTest(unittest.TestCase):
    def test_js_does_not_ascend_from_list_item_for_label(self):
        from core.common.form_filler import _EMPTY_REQUIRED_JS

        self.assertIn(".application-label", _EMPTY_REQUIRED_JS)
        self.assertIn("c.tagName !== 'LI'", _EMPTY_REQUIRED_JS)


if __name__ == "__main__":
    unittest.main()
