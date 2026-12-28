"""Wellfound question handling: shared resolver fallback for custom questions."""
from __future__ import annotations

import unittest

from core.platforms.wellfound.driver import answer_questions

PROFILE = {
    "candidateId": "MK-0001",
    "country": "India",
    "city": "Pune",
    "expectedSalary": "$120,000",
}


class WellfoundAnswerQuestionsTest(unittest.TestCase):
    def test_shared_resolver_answers_compensation_question(self):
        questions = [
            {
                "id": "q1",
                "question": "What is your expected total compensation?",
                "required": True,
                "kind": "text",
            }
        ]
        ok, payload = answer_questions(questions, answer_bank={}, profile=PROFILE)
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
        ok, payload = answer_questions(questions, answer_bank={}, profile=PROFILE)
        self.assertFalse(ok)
        self.assertEqual(payload, [])


if __name__ == "__main__":
    unittest.main()
