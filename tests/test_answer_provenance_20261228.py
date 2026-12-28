"""Answer provenance + question-intent equivalence tests."""

from __future__ import annotations

import unittest

from core.common import answer_provenance as ap


class IntentTest(unittest.TestCase):
    def test_intent_grouping_of_reworded_questions(self) -> None:
        for q in (
            "Are you legally authorized to work in the United States?",
            "Are you authorized to work in the US?",
            "Do you have the right to work in this country?",
            "What is your current work authorization status?",
        ):
            self.assertEqual(ap.intent_for(q), "work_authorization", q)

    def test_sponsorship_and_citizenship_distinct(self) -> None:
        self.assertEqual(ap.intent_for("Will you now or in the future require sponsorship for employment visa status?"), "sponsorship")
        self.assertEqual(ap.intent_for("Are you a U.S. Citizen?"), "citizenship")
        self.assertEqual(ap.intent_for("OFAC: Please indicate whether you are a citizen or lawful permanent resident of any sanctioned country"), "ofac_sanctioned")

    def test_labels_are_normalized(self) -> None:
        self.assertEqual(ap.intent_for("  School* "), "school")
        self.assertEqual(ap.intent_for("Highest level of education"), "education_level")
        self.assertEqual(ap.intent_for("What is your desired salary?"), "salary_expectation")
        self.assertEqual(ap.intent_for(""), "other")

    def test_essay_intent(self) -> None:
        self.assertEqual(ap.intent_for("Why do you want to work here?"), "essay_why_company")
        self.assertEqual(ap.intent_for("What accomplishment are you most proud of?"), "essay_general")


class ProvenanceTest(unittest.TestCase):
    def test_manifest_hashes_answers_and_never_stores_text(self) -> None:
        records = ap.build_manifest(
            {"Are you authorized to work in the US?": "Yes"},
            candidate_id="MK-0001",
            unknown={"Race / Ethnicity": "", "Are you willing to relocate?": "Yes"},
            profile_version="v3",
        )
        self.assertEqual(len(records), 3)
        by_q = {r.canonical_question: r for r in records}
        approved = by_q["Are you authorized to work in the US?"]
        self.assertEqual(approved.approval_status, ap.APPROVED)
        self.assertEqual(approved.question_intent, "work_authorization")
        self.assertEqual(approved.confidence_category, "approved_exact")
        self.assertEqual(len(approved.answer_hash), 32)
        self.assertNotIn("Yes", approved.answer_hash)
        missing = by_q["Race / Ethnicity"]
        self.assertEqual(missing.approval_status, ap.MISSING)
        self.assertEqual(missing.answer_hash, "")
        pending = by_q["Are you willing to relocate?"]
        self.assertEqual(pending.approval_status, ap.RECORDED_PENDING_REVIEW)
        self.assertEqual(pending.profile_version, "v3")

    def test_hash_is_salted_and_stable(self) -> None:
        self.assertEqual(ap.hash_answer("Yes", salt="s"), ap.hash_answer("Yes", salt="s"))
        self.assertNotEqual(ap.hash_answer("Yes", salt="s"), ap.hash_answer("Yes", salt="t"))
        self.assertEqual(ap.hash_answer(""), "")

    def test_candidate_scoping(self) -> None:
        a = ap.build_manifest({"Are you open to relocation?": "Yes"}, candidate_id="MK-0001")
        b = ap.build_manifest({"Are you open to relocation?": "Yes"}, candidate_id="MK-0003")
        self.assertEqual(a[0].question_intent, b[0].question_intent)
        self.assertNotEqual(a[0].candidate_id, b[0].candidate_id)

    def test_unlock_estimates_flag_intents_without_approved_answer(self) -> None:
        records = ap.build_manifest(
            {"Are you authorized to work in the US?": "Yes"},
            candidate_id="MK-0001",
            unknown={"Reference name": "", "Do you consent to text/SMS?": ""},
        )
        est = {d["intent"]: d for d in ap.unlock_estimates(records)}
        self.assertTrue(est["work_authorization"]["has_approved_answer"])
        self.assertEqual(est["work_authorization"]["unlock_distinct_questions"], 0)
        self.assertFalse(est["references"]["has_approved_answer"])
        self.assertEqual(est["references"]["unlock_distinct_questions"], 1)
        self.assertEqual(est["sms_consent"]["unlock_distinct_questions"], 1)

    def test_duplicate_unknown_question_does_not_duplicate_record(self) -> None:
        records = ap.build_manifest(
            {"School": "MIT"},
            candidate_id="MK-0001",
            unknown={"School*": "MIT"},
        )
        # "School" and "School*" normalize to the same canonical question + intent
        self.assertEqual(len(records), 1)

    def test_summary_counts(self) -> None:
        records = ap.build_manifest({"School": "X", "Ethnicity": ""}, candidate_id="MK-0001")
        s = ap.manifest_summary(records, candidate_id="MK-0001")
        self.assertEqual(s["records"], 2)
        self.assertEqual(s["approved"], 1)
        self.assertEqual(s["missing"], 1)
        self.assertEqual(s["candidate_id"], "MK-0001")

    def test_load_json_map_is_tolerant(self) -> None:
        self.assertEqual(ap.load_json_map("/nonexistent/path.json"), {})


if __name__ == "__main__":
    unittest.main()
