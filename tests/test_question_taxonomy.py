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


if __name__ == "__main__":
    unittest.main()
