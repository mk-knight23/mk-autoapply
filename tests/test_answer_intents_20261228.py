"""Tests for the "Why <Company>?" intent fallback in the answer resolver."""

from __future__ import annotations

import unittest

from core.common.answers import lookup, normalize


class WhyCompanyIntentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bank = {"Why do you want to work here?": "I build cloud support automation.", "Why Anthropic?": "Custom Anthropic essay."}

    def test_single_token_company_question_uses_generic_essay(self) -> None:
        self.assertEqual(lookup("Why OpenRouter?", self.bank), "I build cloud support automation.")
        self.assertEqual(lookup("Why Stripe?*", self.bank), "I build cloud support automation.")

    def test_exact_company_answer_wins(self) -> None:
        self.assertEqual(lookup("Why Anthropic?", self.bank), "Custom Anthropic essay.")

    def test_multi_word_questions_are_not_hijacked(self) -> None:
        for q in ("Why are you leaving your current job?", "Why do you want to relocate?",
                  "Why are you interested in this role?", "Why now?", "Why is there a gap in employment?"):
            self.assertIsNone(lookup(q, self.bank), q)

    def test_empty_generic_answer_returns_none(self) -> None:
        self.assertIsNone(lookup("Why OpenRouter?", {"Why do you want to work here?": "  "}))

    def test_normalise_shape_used_by_pattern(self) -> None:
        self.assertEqual(normalize("Why OpenRouter?*"), "why openrouter")

    def test_why_would_you_like_to_work_and_what_excites_you(self) -> None:
        for q in ("Why would you like to work with us and in this role?",
                  "What excites you about Replit?",
                  "Why do you want to join us?"):
            self.assertEqual(lookup(q, self.bank), self.bank["Why do you want to work here?"], q)


if __name__ == "__main__":
    unittest.main()
