"""Tests for the shared 750+ PII-free question taxonomy and candidate-isolated resolver."""

from __future__ import annotations

import json
import unittest

from core.knowledge.resolver import (
    TAXONOMY_PATH,
    VALID_CLASSIFICATIONS,
    build_candidate_catalog,
    load_shared_taxonomy,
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
        p1 = {"candidateId": "MK-9001", "fullName": "Alice Example", "country": "Canada", "city": "Toronto"}
        a1 = {"First Name": "Alice", "What is your official notice period with your current employer?": "TBD"}
        records, summary = build_candidate_catalog(p1, a1)
        self.assertGreaterEqual(summary["total_question_records"], 750)
        self.assertEqual(summary["candidate_id"], "MK-9001")
        for rec in records:
            self.assertIn(rec["answer_status"], VALID_CLASSIFICATIONS)
            self.assertEqual(rec["candidate_id"], "MK-9001")
        by_id = {r["question_id"]: r for r in records}
        self.assertEqual(by_id["identity.full_name"]["answer"], "Alice Example")
        self.assertEqual(by_id["location.country"]["answer"], "Canada")
        self.assertEqual(by_id["availability.notice_period"]["answer_status"], "PLACEHOLDER")
        # Ensure placeholder is NOT counted as usable
        self.assertFalse(by_id["availability.notice_period"]["verification_status"] == "verified")
        # Ensure no fake target claim
        self.assertFalse(summary["target_501_answers_met"])
        self.assertTrue(summary["target_750_questions_met"])
        # Ensure serialized output is clean JSON
        self.assertIsInstance(json.dumps(summary), str)


if __name__ == "__main__":
    unittest.main()
