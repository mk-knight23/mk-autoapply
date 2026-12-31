"""Regression tests ensuring non-owner profiles never receive owner AI defaults."""

from __future__ import annotations

import unittest

from core.profile.payload import build_payload, default_skills


class TestNonOwnerPayloadIsolation(unittest.TestCase):
    def test_non_owner_empty_skills_does_not_leak_owner_ai_skills(self) -> None:
        profile = {
            "candidateId": "MK-9005",
            "fullName": "Candidate Example",
            "skills": [],
            "workPreference": "Remote",
        }
        self.assertEqual(default_skills(profile, {}), [])
        payload = build_payload(profile, {})
        self.assertEqual(payload["candidate_id"], "MK-9005")
        self.assertEqual(payload["skills"], [])
        self.assertEqual(payload["bio"], "")
        self.assertEqual(payload["what_ive_built"], "")
        self.assertEqual(payload["country"], "")
        self.assertTrue(payload["remote_ok"])
        self.assertFalse(payload["relocate_ok"])

    def test_non_owner_explicit_is_owner_false_blocks_defaults(self) -> None:
        profile = {"isOwner": False, "fullName": "Candidate Example"}
        payload = build_payload(profile, {})
        self.assertEqual(payload["candidate_id"], "")
        self.assertEqual(payload["skills"], [])
        self.assertEqual(payload["bio"], "")
        self.assertFalse(payload["remote_ok"])
        self.assertFalse(payload["relocate_ok"])

    def test_legacy_owner_retains_defaults(self) -> None:
        payload = build_payload({"fullName": "Owner"}, {})
        self.assertEqual(payload["candidate_id"], "MK-0001")
        self.assertIn("LangGraph", payload["skills"])
        self.assertIn("Applied AI", payload["bio"])
        self.assertTrue(payload["remote_ok"])
        self.assertTrue(payload["relocate_ok"])


if __name__ == "__main__":
    unittest.main()
