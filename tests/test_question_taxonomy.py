"""Tests for the shared 750+ PII-free question taxonomy, alias safety, and answers.py integration."""

from __future__ import annotations

import json
import unittest

from core.common.answers import lookup as answers_lookup
from core.knowledge.resolver import (
    TAXONOMY_PATH,
    VALID_CLASSIFICATIONS,
    build_candidate_catalog,
    load_shared_taxonomy,
    lookup_via_taxonomy,
)


class SharedQuestionTaxonomyTests(unittest.TestCase):
    def test_taxonomy_has_750_plus_unique_questions_and_no_pii(self) -> None:
        tax = load_shared_taxonomy()
        qs = tax["questions"]
        self.assertGreaterEqual(len(qs), 750)
        self.assertEqual(len({q["question_id"] for q in qs}), len(qs))
        self.assertEqual(len(tax["category_counts"]), 25)
        raw = TAXONOMY_PATH.read_text(encoding="utf-8").lower()
        for forbidden in ("musharraf", "muzammil", "owais", "sufiyan", "asadullah", "mkazi.live", "gmail.com", "wipro", "cognizant", "tru performance"):
            self.assertNotIn(forbidden, raw, f"Private token leaked into shared taxonomy: {forbidden}")

    def test_resolver_is_candidate_isolated_and_honest(self) -> None:
        p1 = {
            "candidateId": "MK-9001",
            "fullName": "Alice Example",
            "country": "Canada",
            "city": "Toronto",
            "currentTitle": "Data Engineer",
            "yearsOfExperience": "4",
        }
        a1 = {
            "First Name": "Alice",
            "What is your official notice period with your current employer?": "TBD",
            "Desired Salary": "110000 CAD",
            "How did you hear about this position?": "Company website",
        }
        records, summary = build_candidate_catalog(p1, a1)
        self.assertGreaterEqual(summary["total_question_records"], 750)
        self.assertEqual(summary["candidate_id"], "MK-9001")
        for rec in records:
            self.assertIn(rec["answer_status"], VALID_CLASSIFICATIONS)
            self.assertEqual(rec["candidate_id"], "MK-9001")
            if rec["verification_status"] != "verified":
                self.assertIsNotNone(rec["dependency_type"])
        by_id = {r["question_id"]: r for r in records}
        self.assertEqual(by_id["identity.full_name"]["answer"], "Alice Example")
        self.assertEqual(by_id["location.country"]["answer"], "Canada")
        self.assertEqual(by_id["availability.notice_period"]["answer_status"], "PLACEHOLDER")
        # Sensitive alias rule recovers Desired Salary without enabling fuzzy false positives
        self.assertEqual(by_id["comp.expected_ctc_annual"]["answer"], "110000 CAD")
        # False positive guard: hear-about MUST NOT map to date_of_birth
        self.assertIsNone(by_id["identity.date_of_birth"]["answer"])
        # Grounded summary generated strictly from profile facts
        self.assertEqual(by_id["background.summary"]["answer_status"], "GROUNDED_GENERATED")
        self.assertIn("Data Engineer", by_id["background.summary"]["answer"] or "")
        # Ensure placeholder is NOT counted as usable
        self.assertNotEqual(by_id["availability.notice_period"]["verification_status"], "verified")
        self.assertFalse(summary["target_501_answers_met"])
        self.assertTrue(summary["target_750_questions_met"])
        self.assertIsInstance(json.dumps(summary), str)

    def test_answers_lookup_integrates_taxonomy_safely(self) -> None:
        prof = {"candidateId": "MK-9002", "country": "United Kingdom", "city": "London", "fullName": "Bob Example"}
        # Non-sensitive canonical question resolves via profile when answers bank misses
        self.assertEqual(answers_lookup("Which city do you currently live in?", {}, profile=prof), "London")
        self.assertEqual(lookup_via_taxonomy("What is your full legal name?", prof), "Bob Example")
        # Sensitive question never autofills via taxonomy fallback
        self.assertIsNone(answers_lookup("What is your date of birth?", {}, profile=prof))
        # Candidate isolation: calling without profile returns None
        self.assertIsNone(answers_lookup("Which city do you currently live in?", {}))

    def test_phase6_guards_fuzzy_corruption_placeholder_shadow_and_reconciliation(self) -> None:
        # Reproduces the Phase 5 MK-0004/MK-0005 corruption: generic YoE / title MUST NOT
        # bleed into SQL/AWS/IAM YoE or city prompts.
        prof = {
            "candidateId": "MK-9004",
            "fullName": "Test Infra",
            "country": "India",
            "city": "",
            "currentTitle": "AI & Automation Engineer",
            "yearsOfExperience": "5",
            "skillsFromTeamPortfolio": [
                {"group": "Scripting", "items": ["Python", "PowerShell"]},
                {"group": "ITSM", "items": ["ServiceNow"]},
            ],
        }
        ans = {
            "Which role are you applying for?": "AI & Automation Engineer",
            "How many years of experience do you have?": "5",
            "Country": "United States",  # conflicts with profile.country="India"
            "What is your official notice period with your current employer?": "TBD",
        }
        records, summary = build_candidate_catalog(prof, ans)
        self.assertTrue(summary["reconciliation_ok"])
        self.assertEqual(sum(summary["counts_by_status"].values()), summary["total_question_records"])
        self.assertEqual(sum(summary["unresolved_by_dependency"].values()), summary["unresolved_total"])
        self.assertEqual(
            summary["usable_supported_answers"] + summary["unresolved_total"],
            summary["total_question_records"],
        )

        by_id = {r["question_id"]: r for r in records}
        # City MUST stay empty (not title)
        self.assertIsNone(by_id["location.city"]["answer"])
        # SQL/AWS/IAM YoE MUST stay None (not "5" from generic YoE)
        self.assertIsNone(by_id["experience.years_sql"]["answer"])
        self.assertIsNone(by_id["experience.years_aws"]["answer"])
        # Country conflict MUST be flagged CONFLICTING and blocked from autofill
        self.assertEqual(by_id["location.country"]["answer_status"], "CONFLICTING")
        self.assertFalse(by_id["location.country"]["allowed_for_autofill"])
        # Team-portfolio skills MUST be indexed and resolve matching tools/tech questions
        self.assertGreaterEqual(summary["skills_indexed"], 3)
        self.assertEqual(by_id["tools.python_general"]["answer_status"], "GROUNDED_GENERATED")
        self.assertIn("Python", by_id["tools.python_general"]["answer"] or "")
        self.assertIn("pending candidate confirmation", (by_id["tools.python_general"]["answer"] or "").lower())
        # Non-sensitive optional unanswered gets OPTIONAL_UNANSWERED (not MISSING_CANDIDATE_FACT)
        self.assertEqual(by_id["identity.middle_name"]["answer_status"], "OPTIONAL_UNANSWERED")
        self.assertEqual(by_id["identity.middle_name"]["dependency_type"], "OPTIONAL_NON_SENSITIVE")

    def test_phase6_placeholder_does_not_shadow_profile_fact(self) -> None:
        prof = {
            "candidateId": "MK-9005",
            "fullName": "Test User",
            "country": "India",
            "city": "Pune",
        }
        ans = {"Which city do you currently live in?": "TBD"}
        records, summary = build_candidate_catalog(prof, ans)
        self.assertTrue(summary["reconciliation_ok"])
        by_id = {r["question_id"]: r for r in records}
        self.assertEqual(by_id["location.city"]["answer"], "Pune")
        self.assertEqual(by_id["location.city"]["answer_status"], "VERIFIED_FACT")

    def test_phase7_exact_match_is_not_automatic_candidate_approval(self) -> None:
        prof = {"candidateId": "MK-9006", "fullName": "Carol Example", "country": "India", "city": "Pune"}
        ans = {"How did you hear about this job opening?": "Company website"}
        records, summary = build_candidate_catalog(prof, ans)
        self.assertTrue(summary["reconciliation_ok"])
        by_id = {r["question_id"]: r for r in records}
        rec = by_id["screening.how_did_you_hear"]
        self.assertEqual(rec["match_method"], "exact")
        self.assertEqual(rec["match_confidence"], 1.0)
        # Exact match establishes matching confidence, NOT automatic approval!
        self.assertFalse(rec["candidate_approved"])
        self.assertEqual(rec["provenance_source"], "UNVERIFIED_LEGACY")
        self.assertEqual(rec["approval_status"], "HISTORICAL_MATCH_UNCONFIRMED")

    def test_phase8_safe_alias_lookup_recovers_title_and_company(self) -> None:
        prof = {
            "candidateId": "MK-9007",
            "fullName": "Dana Example",
            "country": "India",
            "city": "Pune",
            "currentTitle": "Azure Data Engineer",
            "currentCompany": "Example Corp",
        }
        # Recovers high-frequency MK-0002 historical misses cleanly from profile
        self.assertEqual(answers_lookup("Title*", {}, profile=prof), "Azure Data Engineer")
        self.assertEqual(answers_lookup("Current or most recent title held", {}, profile=prof), "Azure Data Engineer")
        self.assertEqual(answers_lookup("Current or last company worked", {}, profile=prof), "Example Corp")
        # Sensitive alias rule never autofills via taxonomy fallback
        self.assertIsNone(answers_lookup("Gender (required)", {}, profile=prof))


if __name__ == "__main__":
    unittest.main()
