"""Unit tests for upgraded Wellfound Ongoing count telemetry and fallback screening answers."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from core.platforms.wellfound import get_ongoing_applications_count
from core.platforms.wellfound.driver import _wellfound_builtin_fallback


class TestWellfoundUpgrades(unittest.TestCase):
    def test_ongoing_applications_count_pagination(self) -> None:
        responses = [
            {"data": {"talent": {"ongoingJobApplications": {"edges": [{"node": {"id": str(i)}} for i in range(12)]}}}},
            {"data": {"talent": {"ongoingJobApplications": {"edges": [{"node": {"id": "13"}}]}}}} ,
        ]
        with patch("core.platforms.wellfound.driver._run_graphql", side_effect=responses):
            total = get_ongoing_applications_count(page=None)
        self.assertEqual(total, 13)

    def test_builtin_fallbacks_cover_signature_phone_and_ai_prompts(self) -> None:
        fixture = {
            "fullName": "Jane Doe",
            "phone": "+1 555 0100",
            "linkedin": "https://linkedin.com/in/jane-doe",
            "github": "https://github.com/jane-doe",
            "website": "https://example.com",
        }
        self.assertEqual(_wellfound_builtin_fallback("Phone Number", fixture), "+1 555 0100")
        self.assertEqual(
            _wellfound_builtin_fallback(
                "By typing my name below, I confirm that the information provided is complete", fixture
            ),
            "Jane Doe",
        )
        # No profile value → unanswered, never an empty-string submission
        self.assertIsNone(_wellfound_builtin_fallback("Phone Number", {}))
        self.assertEqual(_wellfound_builtin_fallback("Do you live in the listed location for this position?"), "No")
        self.assertIn("LangGraph", _wellfound_builtin_fallback("Pick one thing you built with Claude, Cursor, or v0") or "")


if __name__ == "__main__":
    unittest.main()
