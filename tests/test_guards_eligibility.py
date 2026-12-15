"""Tests for the guard layer, eligibility scanner, evidence capture and answer-gap inbox."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common import eligibility, evidence, guards
from scripts.ops import answer_gaps


class TestGuards(unittest.TestCase):
    def test_classification_of_protected_families(self) -> None:
        self.assertEqual(guards.classify_question("What is your gender?"), "self_identification")
        self.assertEqual(guards.classify_question("Race/Ethnicity*"), "self_identification")
        self.assertEqual(guards.classify_question("Will you now or in the future require sponsorship?"), "work_authorization")
        self.assertEqual(guards.classify_question("Are you legally authorized to work in the United States?"), "work_authorization")
        self.assertEqual(guards.classify_question("What are your salary expectations?"), "salary")
        self.assertEqual(guards.classify_question("I consent to the privacy policy"), "consent")
        self.assertEqual(guards.classify_question("I certify that all statements are true and complete"), "legal_declaration")
        self.assertEqual(guards.classify_question("Are you a citizen of Cuba, Iran, North Korea or Syria?"), "export_control")
        # Unprotected questions stay unprotected.
        self.assertIsNone(guards.classify_question("What is your GPA?"))
        self.assertIsNone(guards.classify_question("Why do you want to work here?"))

    def test_exact_bank_lookup_never_fuzzy_matches(self) -> None:
        bank = {"Do you reside in Poland?": "No", "Gender": "Male"}
        self.assertIsNone(guards.exact_bank_lookup("What U.S State do you currently reside in?", bank))
        # Exact + curated intent canonical key still work.
        self.assertEqual(guards.exact_bank_lookup("What is your gender?", bank), "Male")
        self.assertEqual(guards.exact_bank_lookup("Do you reside in Poland?", bank), "No")

    def test_protected_questions_never_get_generated_prose(self) -> None:
        from core.common import form_filler as ff

        profile = {"firstName": "Kazi", "fullName": "Kazi Musharraf", "city": "Remote", "country": "India"}
        # Salary question with an empty bank: no essay, no guess.
        self.assertIsNone(ff.resolve_field_answer("Describe your salary expectations in your own words", {}, profile))
        # Export control with an empty bank: never guessed.
        self.assertIsNone(ff.resolve_field_answer("Are you a citizen of Cuba, Iran, North Korea or Syria?", {}, profile))
        # The curated policy rule for work authorization still applies.
        self.assertEqual(ff.resolve_field_answer("Are you legally authorized to work in the United States?", {}, profile), "No")
        # Non-protected essay prompts still receive the grounded template.
        self.assertTrue(ff.resolve_field_answer("Why do you want to work here?", {}, profile))


class TestEligibility(unittest.TestCase):
    def test_verdicts(self) -> None:
        self.assertEqual(eligibility.scan_text("We are unable to sponsor visas for this role.")["verdict"], "no_sponsorship")
        self.assertEqual(eligibility.scan_text("Please note: no visa sponsorship is available.")["verdict"], "no_sponsorship")
        self.assertEqual(eligibility.scan_text("Visa sponsorship is available for this position.")["verdict"], "sponsorship_offered")
        self.assertEqual(
            eligibility.scan_text("Must be a US citizen and able to obtain a security clearance.")["verdict"],
            "citizenship_or_clearance_required",
        )
        self.assertEqual(eligibility.scan_text("We build LLM tooling in Python and FastAPI.")["verdict"], "unknown")
        self.assertEqual(eligibility.scan_text("")["verdict"], "unknown")
        # Evidence snippet is captured with the verdict.
        res = eligibility.scan_text("Unfortunately we cannot sponsor work visas at this time.")
        self.assertEqual(res["verdict"], "no_sponsorship")
        self.assertTrue(res["signals"][0]["evidence"])

    def test_should_skip_is_env_gated(self) -> None:
        restricted = {"verdict": "no_sponsorship"}
        offered = {"verdict": "sponsorship_offered"}
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MK_ELIGIBILITY_SKIP", None)
            self.assertFalse(eligibility.should_skip(restricted))
        with patch.dict(os.environ, {"MK_ELIGIBILITY_SKIP": "1"}):
            self.assertTrue(eligibility.should_skip(restricted))
            self.assertTrue(eligibility.should_skip({"verdict": "citizenship_or_clearance_required"}))
            self.assertFalse(eligibility.should_skip(offered))
            self.assertFalse(eligibility.should_skip({"verdict": "unknown"}))


class TestEvidence(unittest.TestCase):
    def test_screenshot_and_index_are_written(self) -> None:
        class _Page:
            def screenshot(self, path=None, full_page=False, timeout=None):
                Path(path).write_bytes(b"\x89PNG fake")

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MK_EVIDENCE_DIR": tmp, "MK_EVIDENCE": "1"}):
                out = evidence.save_submission_evidence(_Page(), "https://boards.greenhouse.io/acme/jobs/1", "greenhouse", "greenhouse_submitted")
            self.assertIsNotNone(out)
            self.assertTrue(Path(out).exists())
            index = Path(tmp) / "index.jsonl"
            self.assertTrue(index.exists())
            row = json.loads(index.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["platform"], "greenhouse")
            self.assertEqual(row["reason"], "greenhouse_submitted")

    def test_evidence_is_best_effort(self) -> None:
        class _Broken:
            def screenshot(self, **kwargs):
                raise RuntimeError("page closed")

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MK_EVIDENCE_DIR": tmp, "MK_EVIDENCE": "1"}):
                self.assertIsNone(evidence.save_submission_evidence(_Broken(), "https://x/1", "ashby"))
        with patch.dict(os.environ, {"MK_EVIDENCE": "0"}):
            self.assertIsNone(evidence.save_submission_evidence(object(), "https://x/1", "ashby"))


class TestAnswerGaps(unittest.TestCase):
    def test_build_gaps_ranks_and_flags_answerable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "applications.csv").write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-15T10:00:00,ats,1,Eng,Acme,https://x/1,skipped,required_field_empty: School*,2026\n"
                "2026-12-15T10:01:00,ats,2,Eng,Beta,https://x/2,skipped,required_field_empty: School*,2026\n"
                "2026-12-15T10:02:00,ats,3,Eng,Gamma,https://x/3,skipped,required_field_empty: Which team?,2026\n"
                "2026-12-15T10:03:00,ats,4,Eng,Delta,https://x/4,skipped,required_field_empty: custom_modal_fields,2026\n",
                encoding="utf-8",
            )
            (root / "unknown.json").write_text(json.dumps({"Mystery prompt?": ""}), encoding="utf-8")
            (root / "answers.json").write_text(json.dumps({"School*": "M.S. Bidve"}), encoding="utf-8")

            payload = answer_gaps.build_gaps(
                csv_path=root / "applications.csv",
                unknown_path=root / "unknown.json",
                answers_path=root / "answers.json",
            )
            self.assertEqual(payload["total_blocked_labels"], 3)  # custom_modal_fields is skipped
            top = payload["gaps"][0]
            self.assertEqual(top["question"], "School*")
            self.assertEqual(top["count"], 2)
            self.assertTrue(top["answered_now"])
            by_q = {g["question"]: g for g in payload["gaps"]}
            self.assertFalse(by_q["Which team?"]["answered_now"])
            self.assertIn("Mystery prompt?", by_q)
            self.assertIn("| School* | 2 |", answer_gaps.render_markdown(payload))


if __name__ == "__main__":
    unittest.main(verbosity=2)
