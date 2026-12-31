"""Tests for mass-apply answer coverage and fallback selectors (2026-12-23)."""

import unittest

from core.common.answers import lookup
from core.common.form_filler import _fallback_option_text, _guess_binary_answer, _option_matches, resolve_field_answer


BANK = {
    "When can you start?": "Immediately",
    "What is the earliest date you can join us?": "Immediately",
    "Data Consent": "Yes",
    "How did you hear about us?": "LinkedIn",
    "Are any of your family members currently employed by this company?": "No",
    "Do you hold an active security clearance?": "No",
    "Do you have a PhD?": "No",
    "Do you meet all the qualifications for this role?": "Yes",
    "Are you willing to participate in pre-employment drug screening?": "Yes",
    "Are you a current or former employee of this company?": "No",
    "Are you legally allowed to work at the location you are applying for?": "No",
    "Expected Hourly Rate": "60",
    "What is your expected salary?": "120000",
    "What interests you about working for this company?": "I build applied AI.",
    "Why do you want to work here?": "Applied AI.",
    "If Yes, please provide previous employment details. Type N/A if not applicable.": "N/A",
    "Where are you currently working?": "Independent AI & Digital Solutions",
    "Are you authorized to work in the US?": "No",
    "Are you legally authorized to work in the United States?": "No",
    "Do you have the right to work in this country without restriction?": "No",
    "Are you a member of at least 1 US state bar?": "No",
    "Are you willing to meet the travel expectations for this position?": "Yes",
    "Address": "Pune, Maharashtra, India",
    "Mailing Address": "Pune, Maharashtra, India",
    "How many years of experience do you have leading Enterprise Applications or IT organizations?": "0",
    "Currently Annual CTC (With Break-up)": "120000",
}


class MassApplyAnswerTests(unittest.TestCase):
    def test_new_question_phrasings_resolve(self):
        cases = {
            "What is the earliest date you can join us?": "Immediately",
            "Do you authorize the company to text you? Standard text messaging rates apply.": "Yes",
            "I give Innovative Systems LLC permission to contact me via text message regarding my interest in employment.": "Yes",
            "Data Consent — Do you agree to allow Apollo to contact you about job opportunities for up to 2 years?": "Yes",
            "Please let us know if any of your family members are currently employed by Paytm or any of its subsidiaries.": "No",
            "How did you notice this job?": "LinkedIn",
            "What is your hourly expectation for this position?": "60",
            "What is your desired base salary?": "120000",
            "What is your desired pay for this role?": "120000",
            "Do you have an active top-secret or CBP clearance?": "No",
            "Do you have a PhD in Computer Science or similar?": "No",
            "Are you willing to participate in pre-employment drug screening?": "Yes",
            "Do you meet all the qualifications in the position?": "Yes",
            "Are you a current NBCUniversal, Comcast, Sky or Universal Destinations & Experiences employee?": "No",
            "Are you legally allowed to work at the location you're applying for?": "No",
            "Do you currently have legal authorization to work in the country in which the job you're applying for?": "No",
            "What is it about Gamma or this specific role that made you apply?": "I build applied AI.",
            "What about this role, and Sourcegraph as a company, aligns with what you're looking for next?": "I build applied AI.",
            "If Yes, please provide previous employment details. Type N/A if not applicable.": "N/A",
            "Where are you currently working?": "Independent AI & Digital Solutions",
            "What is your current permanent address?": "Pune, Maharashtra, India",
            "Are you willing to meet the travel expectations for this position?": "Yes",
            "How many years of experience do you have leading Enterprise Applications or IT organizations?": "0",
            "Are you a member of at least 1 US state bar?": "No",
        }
        for q, expected in cases.items():
            with self.subTest(q=q):
                self.assertEqual(lookup(q, BANK), expected)

    def test_guess_binary_answer(self):
        self.assertEqual(_guess_binary_answer("Do you agree to allow Apollo to contact you about job opportunities?"), "Yes")
        self.assertEqual(_guess_binary_answer("Will you now or in the future require sponsorship or a work visa?"), "Yes")
        self.assertEqual(_guess_binary_answer("Are you legally authorized to work in the country where this position is located?"), "No")
        self.assertEqual(_guess_binary_answer("Do you currently have legal authorization to work in the country in which the job you're applying for?"), "No")
        self.assertEqual(_guess_binary_answer("Do you have a PhD in Computer Science?"), "No")
        self.assertEqual(_guess_binary_answer("Are you a current or former employee of this company?"), "No")
        self.assertEqual(_guess_binary_answer("Are you willing to participate in pre-employment drug screening?"), "Yes")

    def test_fallback_option_text(self):
        profile = {"city": "Remote", "country": "India"}
        self.assertEqual(_fallback_option_text(["Yes", "No"], "Do you authorize the company to text you?", profile), "No")
        self.assertEqual(_fallback_option_text(["", "Remote", "Mumbai", "Pune"], "Which location are you applying for?", profile), "Remote")
        self.assertEqual(_fallback_option_text(["I agree", "No, I do not agree"], "Data Consent — Do you agree to allow us to contact you?", profile), "I agree")
        self.assertEqual(_fallback_option_text(["No, I do not agree", "I agree"], "Do you agree to allow Apollo to contact you?", profile), "I agree")
        self.assertEqual(_fallback_option_text(["Yes", "No"], "Are you legally authorized to work in the country where this role is located?", profile), "No")
        self.assertEqual(_fallback_option_text(["Alpha", "Beta"], "Pick a team", profile), "Alpha")
        self.assertIsNone(_fallback_option_text(["Select one", "--"], "Pick a team", profile))

    def test_outside_us_and_ashby_consent_upgrades(self):
        self.assertTrue(_option_matches("Outside of the U.S. & Canada", "Outside US (India)"))
        self.assertTrue(_option_matches("Not in the US", "Outside US (India)"))
        self.assertTrue(_option_matches("International", "Outside US (India)"))
        self.assertEqual(
            resolve_field_answer(
                "Trust is one of Sierra's values, please acknowledge our terms", {}, {}
            ),
            "Yes",
        )
        self.assertEqual(
            resolve_field_answer(
                "I certify the information provided is true, complete, and reflects my own experience.", {}, {}
            ),
            "Yes",
        )
        prof = {
            "country": "India",
            "college": "M.S. Bidve Engineering College, Latur",
            "cgpa": "8.5/10",
            "graduationYear": "2022",
            "education": [{"school": "M.S. Bidve Engineering College, Latur", "endDate": "Aug 2022"}],
        }
        self.assertEqual(resolve_field_answer("Which university are you currently attending or did you last attend?", {}, prof), "M.S. Bidve Engineering College, Latur")
        self.assertEqual(resolve_field_answer("GPA (Undergraduate)*", {}, prof), "8.5/10")
        self.assertEqual(resolve_field_answer("Graduation Date", {}, prof), "Aug 2022")
        self.assertEqual(resolve_field_answer("Please select the country in which you currently reside", {}, prof), "India")
        self.assertEqual(resolve_field_answer("Please choose the country in which you are located.*", {}, prof), "India")
        self.assertEqual(resolve_field_answer("Are you located on the East Coast of the United States?*", {}, prof), "No")
        self.assertEqual(resolve_field_answer("Are you fluent in either German or Dutch?*", {}, prof), "No")
        self.assertEqual(resolve_field_answer("What compensation are you targeting?", {}, prof), "$120,000 USD")
        self.assertEqual(resolve_field_answer("What is your expected monthly salary in USD?", {}, prof), "3000")
        self.assertEqual(resolve_field_answer("Have you owned back-end, API or platform products?", {}, prof), "Yes")
        self.assertTrue("LangGraph" in (resolve_field_answer("Have you built AI agents? If so, please elaborate.*", {}, prof) or ""))
        self.assertEqual(resolve_field_answer("Bestätigung der Datenschutzerklärung*", {}, prof), "Yes")
        self.assertEqual(resolve_field_answer("Wolt Recruitment Privacy Statement", {}, prof), "Yes")
        self.assertTrue(_option_matches("Ja", "Yes"))


if __name__ == "__main__":
    unittest.main()
