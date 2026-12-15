"""Indeed SmartApply answer resolution: shared resolver, guards, option picking."""

from __future__ import annotations

import unittest

from core.common.answers import lookup
from core.common.form_filler import resolve_field_answer
from core.platforms.indeed.driver import pick_option_text

PROFILE = {"firstName": "Kazi", "lastName": "Musharraf", "country": "India", "phone": "+919999999999"}

AUTH_WITHOUT_SPONSORSHIP = (
    "Are you legally authorized to work in the United States WITHOUT the need for "
    "sponsorship either now or in the future? *"
)


class TestIndeedAnswerResolution(unittest.TestCase):
    def test_sponsorship_intent_never_answers_authorization_question(self) -> None:
        # Regression: the sponsorship intent key fuzzy-mapped this authorization question
        # to "Yes" (from "Will you … require sponsorship…"), a false attestation.
        bank = {
            "Will you now or in the future require sponsorship for employment visa status?": "Yes",
            "Are you authorized to work in the US?": "No",
        }
        self.assertEqual(lookup(AUTH_WITHOUT_SPONSORSHIP, bank), "No")

    def test_sponsorship_question_still_answers_yes(self) -> None:
        bank = {"Will you now or in the future require sponsorship for employment visa status?": "Yes"}
        self.assertEqual(lookup("Will you now or in the future require sponsorship for employment visa status? *", bank), "Yes")
        self.assertEqual(lookup("Do you require visa sponsorship now or in the future?", bank), "Yes")

    def test_resolver_answers_blocking_authorization_questions_truthfully(self) -> None:
        for q in (
            AUTH_WITHOUT_SPONSORSHIP,
            "Are you legally authorized to work in the hiring country? *",
            "Are you legally eligible to work in the country listed in this job posting, without the need for visa sponsorship? *",
        ):
            self.assertEqual(resolve_field_answer(q, {}, PROFILE), "No", q)

    def test_resolver_answers_experience_question_from_bank(self) -> None:
        bank = {"How many years do you have exposure in AI? *": "3"}
        self.assertEqual(resolve_field_answer("How many years do you have exposure in AI? *", bank, PROFILE), "3")

    def test_pick_option_text_plain_yes_no(self) -> None:
        self.assertEqual(pick_option_text(["Yes", "No"], "No"), "No")

    def test_pick_option_text_verbose_yes_no_respects_leading_token(self) -> None:
        opts = [
            "Yes, I am authorized to work without sponsorship",
            "No, I require sponsorship now or in the future",
        ]
        self.assertEqual(pick_option_text(opts, "No"), "No, I require sponsorship now or in the future")
        self.assertEqual(pick_option_text(opts, "Yes"), "Yes, I am authorized to work without sponsorship")

    def test_pick_option_text_degree_and_unknown(self) -> None:
        self.assertEqual(pick_option_text(["Doctorate", "Masters Degree", "Bachelors Degree"], "Bachelors Degree"), "Bachelors Degree")
        self.assertIsNone(pick_option_text(["Red", "Blue"], "Green"))


if __name__ == "__main__":
    unittest.main()
