"""U.S. state pickers that name the "Not in the US" escape option in their own label.

Regression for the MK-0002 2026-12-29 run: 5 skips were
``required_field_empty: Please select your current state of residence. Select
"Not in the US" if you reside outside the United States.`` — the resolver returned
``Outside US (India)``, which matches no option in a US-states-only picker, so the
required field stayed empty and the application was skipped.

A non-US candidate must answer the option the form itself names; a US candidate keeps
their own state; unrelated "state" questions are untouched.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common import form_filler

_LABEL = (
    'Please select your current state of residence. Select "Not in the US" if you reside '
    'outside the United States.'
)


class OutsideUsStatePickerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.india = {"country": "India", "state": "Maharashtra", "city": "Pune", "candidateId": "MK-0002"}
        self.us = {"country": "United States", "state": "Texas", "city": "Austin", "candidateId": "MK-0002"}

    def test_non_us_candidate_uses_the_option_named_in_the_label(self) -> None:
        self.assertEqual(form_filler._resolve_field_answer(_LABEL, {}, self.india), "Not in the US")

    def test_us_candidate_keeps_own_state(self) -> None:
        self.assertEqual(form_filler._resolve_field_answer(_LABEL, {}, self.us), "Texas")

    def test_generic_state_picker_still_uses_outside_us_phrase(self) -> None:
        self.assertEqual(
            form_filler._resolve_field_answer("State/Province of residence", {}, self.india),
            "Outside US (India)",
        )

    def test_state_question_without_escape_option_is_unchanged(self) -> None:
        # No "Not in the US" wording -> the generic outside-US label applies, not a US option.
        self.assertEqual(
            form_filler._resolve_field_answer("What is your state of residence?", {}, self.india),
            "Outside US (India)",
        )


if __name__ == "__main__":
    unittest.main()
