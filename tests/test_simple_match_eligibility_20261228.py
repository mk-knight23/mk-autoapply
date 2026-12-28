"""Simple-match eligibility mode (MK_ELIGIBILITY_SIMPLE=1) for maximum applications."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from core.common import eligibility


class SimpleMatchEligibilityTest(unittest.TestCase):
    def _env(self, **kw):
        env = {"MK_ELIGIBILITY_SIMPLE": "1", "MK_ELIGIBILITY_SKIP": "1"}
        env.update(kw)
        return mock.patch.dict(os.environ, env)

    def test_simple_mode_accepts_senior_titles_and_clearance(self):
        with self._env():
            res = eligibility.evaluate_posting_eligibility(
                "Director of AI Engineering",
                "Must be a US citizen. Requires 15 years experience. Remote US only.",
                profile={"country": "India", "yearsOfExperience": "3", "requiresSponsorship": True},
            )
        self.assertEqual(res["decision"], "eligible")

    def test_simple_mode_accepts_cloud_support_for_target_roles(self):
        with self._env():
            res = eligibility.evaluate_posting_eligibility(
                "Cloud Support Engineer",
                "",
                profile={"country": "India", "targetRoles": ["Cloud Support Engineer"]},
                min_description_chars=0,
            )
        self.assertEqual(res["decision"], "eligible")

    def test_simple_mode_accepts_short_description_tech_title(self):
        with self._env():
            res = eligibility.evaluate_posting_eligibility(
                "Software Engineer", "", profile={"country": "India"}
            )
        self.assertEqual(res["decision"], "eligible")

    def test_simple_mode_rejects_non_tech_title(self):
        with self._env():
            res = eligibility.evaluate_posting_eligibility(
                "Sales Manager", "", profile={"country": "India"}
            )
        self.assertEqual(res["decision"], "ineligible")
        self.assertEqual(res["reason"], "outside_target_roles")

    def test_simple_mode_disables_should_skip_hard_verdicts(self):
        with self._env():
            self.assertFalse(eligibility.should_skip({"verdict": "no_sponsorship"}))
            self.assertFalse(eligibility.should_skip({"verdict": "citizenship_or_clearance_required"}))

    def test_default_mode_unchanged(self):
        with mock.patch.dict(os.environ, {"MK_ELIGIBILITY_SIMPLE": "", "MK_ELIGIBILITY_SKIP": "0"}):
            res = eligibility.evaluate_posting_eligibility(
                "Cloud Support Engineer", "Some description", profile={"country": "India"}
            )
            self.assertEqual(res["reason"], "outside_target_roles")
            res2 = eligibility.evaluate_posting_eligibility(
                "Director of AI Engineering", "", profile={"country": "India"}
            )
            self.assertEqual(res2["reason"], "role_seniority_mismatch")


if __name__ == "__main__":
    unittest.main()
