"""Answer-gap loop (scripts/ops/answer_loop.py) + deterministic rule upgrades."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from core.common.form_filler import resolve_field_answer

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("answer_loop", ROOT / "scripts" / "ops" / "answer_loop.py")
loop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loop)

PROFILE = {
    "yearsOfExperience": "3",
    "country": "India",
    "github": "https://github.com/mk-knight23",
    "firstName": "Kazi",
    "fullName": "Kazi Musharraf",
}
BANK = {"What is your expected salary?": "$100,000 - $140,000 USD"}


class TestAnswerLoopTool(unittest.TestCase):
    def test_collect_unanswered_reads_only_unanswered_reasons_since(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "applications.csv"
            csv_path.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-15T14:00:00,indeed,1,A,C,u,skipped,unanswered_required_question: Do you need a visa?,x\n"
                "2026-12-15T14:01:00,ats,2,B,C,u,skipped,required_field_empty: Degree*,x\n"
                "2026-12-15T14:02:00,ats,3,C,C,u,submitted,,x\n"
                "2026-12-15T10:00:00,ats,4,D,C,u,skipped,unanswered_required_question: Old question,x\n",
                encoding="utf-8",
            )
            pairs = loop.collect_unanswered(csv_path, "2026-12-15T13:00:00")
            self.assertEqual(pairs, [("indeed", "Do you need a visa?"), ("ats", "Degree*")])

    def test_classify_questions_open_mismatch_covered(self) -> None:
        pairs = [
            ("indeed", "Do you need a visa?"),
            ("indeed", "Do you need a visa?"),
            ("ats", "What is your favourite paint colour?"),
        ]
        open_qs, mismatches, covered = loop.classify_questions(pairs, BANK, PROFILE)
        self.assertEqual(open_qs, ["What is your favourite paint colour?"])
        self.assertEqual(mismatches, [])
        self.assertIn("Do you need a visa?", covered)
        self.assertEqual(covered["Do you need a visa?"], "Yes")

    def test_mismatch_flags_number_for_yesno_question(self) -> None:
        pairs = [("ats", "Do you have 2+ years of professional software development experience? *")]
        open_qs, mismatches, covered = loop.classify_questions(pairs, BANK, PROFILE)
        self.assertEqual(open_qs, [])
        self.assertEqual(mismatches, [])
        self.assertEqual(covered[pairs[0][1]], "Yes")

    def test_build_report_has_all_sections(self) -> None:
        report = loop.build_report([("indeed", "Do you need a visa?")], BANK, PROFILE, 10)
        self.assertIn("## OPEN", report)
        self.assertIn("## MISMATCH", report)
        self.assertIn("## COVERED", report)
        self.assertIn("Do you need a visa?", report)


class TestDeterministicRuleUpgrades(unittest.TestCase):
    def test_threshold_experience_is_yes_no(self) -> None:
        self.assertEqual(resolve_field_answer("Do you have 2+ years of professional software development experience? *", {}, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Do you have 10+ years of experience with C++?", {}, PROFILE), "No")

    def test_degree_questions_are_yes_no(self) -> None:
        for q in (
            "Do you have a bachelor's degree in Software Development, Data Science, or a closely related field?",
            "Do you currently possess a Bachelor's Degree?",
            "Do you possess the necessary degree mentioned in the job description?",
            "Have you completed your bachelor's degree? If not, what is your expected conferral date?",
        ):
            self.assertEqual(resolve_field_answer(q, {}, PROFILE), "Yes", q)

    def test_clearance_questions(self) -> None:
        self.assertEqual(resolve_field_answer("Do you possess an active TS/SCI with CI Poly security clearance?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Are you able to obtain and maintain a U.S. government security clearance?", {}, PROFILE), "Yes")

    def test_location_and_visibility_rules(self) -> None:
        self.assertEqual(resolve_field_answer("Are you either local to CA/AZ/NC?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Are you local to Ohio?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Is your permanent residence in the United Kingdom?*", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("What is your tax residence?*", {}, PROFILE), "India")

    def test_work_authorization_and_status(self) -> None:
        self.assertEqual(resolve_field_answer("Are you legally permitted to work in the US?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("2. What's your visa status?", {}, PROFILE), "No" if False else "Require Visa Sponsorship")

    def test_visa_opt_cpt_and_language(self) -> None:
        self.assertEqual(resolve_field_answer("Are you currently on OPT or CPT?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Do you speak English and Korean fluently?", {}, PROFILE), "No")

    def test_salary_short_phrasings_use_bank(self) -> None:
        self.assertEqual(resolve_field_answer("Salary expected", BANK, PROFILE), "$100,000 - $140,000 USD")
        self.assertEqual(resolve_field_answer("Salary or Wage Desired:", BANK, PROFILE), "$100,000 - $140,000 USD")

    def test_where_did_you_hear_and_github_link(self) -> None:
        self.assertEqual(resolve_field_answer("Where did you see or hear about this job?*", {}, PROFILE), "Job Board")
        self.assertEqual(
            resolve_field_answer("Do you have any publicly available projects or a Git repository that you would like to showcase?", {}, PROFILE),
            "https://github.com/mk-knight23",
        )

    def test_drug_test_catholic_and_essay(self) -> None:
        self.assertEqual(resolve_field_answer("Are you willing to submit to additional post-offer, pre-employment Drug Test if required by the client?", {}, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Are you currently a practicing Catholic?", {}, PROFILE), "No")
        essay = resolve_field_answer("Which AI coding tools do you regularly use, and how have you used them?", {}, PROFILE, company="Acme", job_title="AI Engineer")
        self.assertTrue(essay and len(essay) > 40)

    def test_round_two_rules(self) -> None:
        self.assertEqual(resolve_field_answer("Are you at least eighteen (18) years old (or if not, do you have a work permit)?", {}, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Do you live near one of our offices? Carlsbad, CA  Marietta, GA  New York, NY", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Are you able to meet the attendance requirements for this position?", {}, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Have you trained an LLM on a multi-GPU cluster (8+ GPUs)?*", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("What is the source of your right to work where this role is listed?*", {}, PROFILE), "Require Visa Sponsorship")
        self.assertEqual(resolve_field_answer("When was your polygraph last active or adjudicated?", {}, PROFILE), "N/A")
        self.assertEqual(resolve_field_answer("EXPORT COMPLIANCE*", {}, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Are you based and plan to work from Australia?*", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Do you currently live in Brazil or Argentina and have the right to work there without visa sponsorship?*", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Are you located in India?", {}, PROFILE), "Yes")
        self.assertEqual(
            resolve_field_answer("Employers can find you\nYour profile can appear in employer searches on Indeed, and they can contact you.", {}, PROFILE),
            "Yes",
        )
        backend = resolve_field_answer(
            "What backend languages and frameworks (e.g., Node.js/Express, Python/Django, Java/Spring Boot) are you most comfortable using to build APIs?",
            {}, PROFILE,
        )
        self.assertIn("FastAPI", backend or "")
        self.assertTrue(resolve_field_answer("How would you contribute to the team?*", {}, PROFILE, company="Acme", job_title="AI Engineer"))

    def test_round_three_rules(self) -> None:
        self.assertEqual(resolve_field_answer("Race (*Please select one option that best describes how you identify*)*", {}, PROFILE), "Asian")
        self.assertEqual(resolve_field_answer("Years of Work Experience*", {}, PROFILE), "3")
        self.assertEqual(
            resolve_field_answer(
                "Some roles at CoreWeave require a live paired coding exercise in Python or Go. Which programming language(s) do you prefer to use?*",
                {}, PROFILE,
            ),
            "Python",
        )
        self.assertEqual(resolve_field_answer("Have you served in the military?*", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Do you have any relatives or household members working at Axogen or an Axogen partner currently? If yes, who?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("How soon can you join?", {}, PROFILE), "Immediately")
        self.assertEqual(resolve_field_answer("Which cloud platform have you secured most extensively (AWS, Azure, or GCP)?", {}, PROFILE), "Azure")
        self.assertEqual(resolve_field_answer("Are you from the Philippines?", {}, PROFILE), "No")
        self.assertEqual(resolve_field_answer("Are you from India?", {}, PROFILE), "Yes")
        self.assertEqual(resolve_field_answer("Are you a Canadian citizen or a Canadian permanent resident?*", {}, PROFILE), "No")
        for essay_q in (
            "How much did content from the DoorDash Engineering blog influence your decision to apply for a role at DoorDash?*",
            "What types of agents have you built? How many? Please provide some information",
            "If you could design your dream project here, what would it be?",
        ):
            essay = resolve_field_answer(essay_q, {}, PROFILE, company="Acme", job_title="AI Engineer")
            self.assertTrue(essay and len(essay) > 40, essay_q)

    def test_round_four_rules(self) -> None:
        self.assertEqual(
            resolve_field_answer(
                "Are you eligible to obtain and maintain SCI access, or do you already hold an active TS/SCI?",
                {}, PROFILE,
            ),
            "No",
        )
        self.assertEqual(resolve_field_answer("Do you have experience in the insurance industry?", {}, PROFILE), "No")
        self.assertEqual(
            resolve_field_answer("Are you within a 60 mile radius of the Rockville, MD office?", {}, PROFILE),
            "No",
        )
        self.assertEqual(
            resolve_field_answer(
                "This role involves occasional collaboration with our China-based team. Do you have any proficiency in Mandarin (spoken or written) that could support communication? This is not a requirement, but a nice-to-have skill.",
                {}, PROFILE,
            ),
            "No",
        )
        self.assertEqual(
            resolve_field_answer(
                "Sms Consent - By selecting yes, I consent to Swift Transportation or Knight Transportation contacting me via text message regarding potential job opportunities and steps in the application and/or hiring process.",
                {}, PROFILE,
            ),
            "No",
        )


if __name__ == "__main__":
    unittest.main()
