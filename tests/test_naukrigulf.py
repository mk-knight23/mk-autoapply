"""NaukriGulf discovery card parser + UAE queue checks."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "discover_naukrigulf", Path(__file__).parent.parent / "scripts" / "tools" / "discover_naukrigulf.py"
)
assert _SPEC and _SPEC.loader
MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(MOD)


class TestNaukriGulfDiscovery(unittest.TestCase):
    def test_parse_card_dubai(self) -> None:
        rec = MOD.parse_card(
            "https://www.naukrigulf.com/machine-learning-engineer-jobs-in-dubai-uae-in-dicetek-llc-6-to-7-years-m-cd-41691-jid-041126000127",
            "Machine Learning Engineer\n\nDicetek LLC",
        )
        self.assertIsNotNone(rec)
        self.assertEqual(rec["job_id"], "naukrigulf:041126000127")
        self.assertEqual(rec["title"], "Machine Learning Engineer")
        self.assertEqual(rec["company"], "Dicetek LLC")
        self.assertEqual(rec["location"], "Dubai")
        self.assertEqual(rec["apply_destination"], "naukrigulf_login_required")

    def test_parse_card_rejects_missing_jid(self) -> None:
        self.assertIsNone(MOD.parse_card("https://www.naukrigulf.com/some-job", "AI Engineer"))

    def test_ai_title_filter(self) -> None:
        self.assertTrue(MOD._AI_TITLE.search("Staff Machine Learning Engineer"))
        self.assertTrue(MOD._AI_TITLE.search("GenAI Platform Lead"))
        self.assertFalse(MOD._AI_TITLE.search("Electrical Substation Design Engineer"))


if __name__ == "__main__":
    unittest.main()
