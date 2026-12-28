"""Wellfound question handling: shared resolver fallback for custom questions.

Every call passes an explicit temp ``answers_path``: the driver's default is the
cwd's ``answers.json``, and when the suite runs from a runtime root that file is the
live candidate answer bank — a test must never append to it (it once added a key to
``~/.mk-autoapply-live/answers.json``).
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.platforms.wellfound.driver import answer_questions

PROFILE = {
    "candidateId": "MK-0001",
    "country": "India",
    "city": "Pune",
    "expectedSalary": "$120,000",
}


class WellfoundAnswerQuestionsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.answers_path = str(Path(self._tmp.name) / "answers.json")

    def tearDown(self):
        self._tmp.cleanup()

    def test_shared_resolver_answers_compensation_question(self):
        questions = [
            {
                "id": "q1",
                "question": "What is your expected total compensation?",
                "required": True,
                "kind": "text",
            }
        ]
        ok, payload = answer_questions(questions, answer_bank={}, profile=PROFILE, answers_path=self.answers_path)
        self.assertTrue(ok)
        self.assertEqual(payload[0]["answer"], "$120,000")

    def test_unknown_required_question_stays_unanswered(self):
        questions = [
            {
                "id": "q2",
                "question": "Share your best-performing social media posts that show your growth instincts",
                "required": True,
                "kind": "text",
            }
        ]
        ok, payload = answer_questions(questions, answer_bank={}, profile=PROFILE, answers_path=self.answers_path)
        self.assertFalse(ok)
        self.assertEqual(payload, [])
        # the gap is still recorded for the review queue — in the temp file, not the cwd
        self.assertIn("best-performing social media", Path(self.answers_path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
