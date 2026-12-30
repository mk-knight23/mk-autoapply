"""Regression tests for Phase 3 fixes: non-owner geography/work-auth, throttle resolution, and CDP hydration wait."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.automation.engines.cdp_engine import CdpBrowserEngine
from core.common.form_filler import _fallback_option_text, _guess_binary_answer
from core.runner.workers import build_throttles


class NonOwnerFallbackIsolationTests(unittest.TestCase):
    def test_fallback_option_text_never_picks_owner_region_for_non_owner(self) -> None:
        profile = {"candidateId": "MK-0099", "country": "Canada", "city": "Toronto"}
        opts = ["Select...", "Pune, India", "Bengaluru, India", "London, UK"]
        chosen = _fallback_option_text(opts, "Preferred office location?", profile)
        self.assertNotIn("India", chosen or "")
        self.assertNotIn("Pune", chosen or "")
        self.assertNotIn("Bengaluru", chosen or "")

    def test_fallback_option_text_matches_non_owner_city_and_state(self) -> None:
        profile = {"candidateId": "MK-0099", "country": "India", "city": "Jaipur", "state": "Rajasthan"}
        opts = ["Select...", "Pune, Maharashtra", "Jaipur, Rajasthan", "Hyderabad, Telangana"]
        chosen = _fallback_option_text(opts, "Preferred office location?", profile)
        self.assertEqual(chosen, "Jaipur, Rajasthan")

    def test_guess_binary_answer_respects_non_owner_country_and_missing_facts(self) -> None:
        us_profile = {"candidateId": "MK-0099", "country": "United States", "requiresSponsorship": False}
        self.assertEqual(_guess_binary_answer("Are you legally authorized to work in the United States?", us_profile), "Yes")
        self.assertEqual(_guess_binary_answer("Will you require visa sponsorship?", us_profile), "No")
        missing_profile = {"candidateId": "MK-0099"}
        self.assertIsNone(_guess_binary_answer("Are you legally authorized to work in the United States?", missing_profile))
        self.assertIsNone(_guess_binary_answer("Will you require visa sponsorship?", missing_profile))


class BuildThrottlesCapResolutionTests(unittest.TestCase):
    def test_respects_most_restrictive_finite_cap_and_explicit_unlimited(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "applications.csv"
            t_finite = build_throttles({"throttle": {"max_per_day": 25}, "ats": {"max_per_day": 250}}, csv_path)
            self.assertEqual(t_finite["ats"].max_per_day, 25)
            self.assertEqual(t_finite["linkedin"].max_per_day, 25)

            t_unlim = build_throttles({"throttle": {"max_per_day": 0}}, csv_path)
            self.assertEqual(t_unlim["ats"].max_per_day, 0)

            t_missing = build_throttles({}, csv_path)
            self.assertEqual(t_missing["ats"].max_per_day, 250)


class CdpWaitForReadyHydrationTests(unittest.TestCase):
    def test_wait_for_ready_does_not_exit_early_on_zero_cards(self) -> None:
        seq = iter([0, 0, 0, 4, 4, 4])
        page = mock.MagicMock()
        page.evaluate.side_effect = lambda _expr: next(seq)
        engine = CdpBrowserEngine.__new__(CdpBrowserEngine)
        with mock.patch("core.automation.engines.cdp_engine.time.sleep", return_value=None):
            ok = engine.wait_for_ready(page, timeout=1.0, marker=None)
        self.assertTrue(ok)
        self.assertEqual(page.evaluate.call_count, 6)


if __name__ == "__main__":
    unittest.main()
