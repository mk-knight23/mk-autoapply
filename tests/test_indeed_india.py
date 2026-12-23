"""Regression tests for Indeed India / SmartApply / direct redirect / status fixes."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.throttle import Throttle  # noqa: E402
from core.platforms.indeed import driver as indeed_driver  # noqa: E402
from scripts.run import run_indeed  # noqa: E402


class TestIndeedIndiaFixes(unittest.TestCase):
    def test_authorization_policy_handles_india_without_sponsorship_wording(self) -> None:
        page = SimpleNamespace(url="https://smartapply.indeed.com/beta/indeedapply/form/ooc-question")
        profile = {"country": "India"}

        # Country alone never infers legal work authorization or visa sponsorship status.
        self.assertIsNone(
            indeed_driver._authorization_policy(
                "Are you authorized to work in India without visa sponsorship? *",
                page,  # type: ignore[arg-type]
                profile,
                listing_url="https://www.indeed.com/viewjob?jk=8e188c0a6e8a262a",
            ),
        )
        self.assertIsNone(
            indeed_driver._authorization_policy(
                "Are you legally authorized to work in the country in which you are applying?",
                page,  # type: ignore[arg-type]
                profile,
                listing_url="https://in.indeed.com/viewjob?jk=8e188c0a6e8a262a",
            ),
        )
        self.assertIsNone(
            indeed_driver._authorization_policy(
                "Are you authorized to work in the United States without visa sponsorship? *",
                page,  # type: ignore[arg-type]
                profile,
            ),
        )
        self.assertFalse(
            indeed_driver._is_home_country_sponsorship_no(
                "Will you require visa sponsorship to work in India?",
                page,  # type: ignore[arg-type]
                profile,
            )
        )

    def test_named_fields_handle_local_phone_and_locality(self) -> None:
        prof = {"phone": "+1 407-537-0672", "city": "Remote", "country": "India"}
        bank = {"Current location": "Pune, Maharashtra, India"}
        self.assertEqual(indeed_driver._value_for_named_field("phone", prof, strip_dial_prefix="+1"), "4075370672")
        self.assertEqual(indeed_driver._value_for_named_field("phone", prof), "+14075370672")
        self.assertEqual(
            indeed_driver._value_for_named_field("location-locality", prof, answer_bank=bank),
            "Pune, Maharashtra, India",
        )

    def test_resolve_apply_root_pierces_nested_preload_iframe(self) -> None:
        inner_frame = MagicMock(name="inner_frame")
        outer_frame = MagicMock(name="outer_frame")
        inner_loc = MagicMock()
        inner_loc.count.return_value = 1
        outer_frame.locator.return_value = inner_loc
        outer_frame.frame_locator.return_value.first = inner_frame

        outer_loc = MagicMock()
        outer_loc.count.return_value = 1
        page = MagicMock()
        page.locator.return_value = outer_loc
        page.frame_locator.return_value.first = outer_frame

        resolved = indeed_driver._resolve_apply_root(page)
        self.assertIs(resolved, inner_frame)

    def test_pick_auth_option_verbose_right_to_work(self) -> None:
        opts = [
            "I am not authorized to work in this location",
            "I require sponsorship to work in this location",
            "Citizen or Permanent Resident (no sponsorship required)",
        ]
        self.assertIsNone(indeed_driver._pick_auth_option(opts, "Yes"))
        self.assertIsNone(indeed_driver._pick_auth_option(opts[:2], "Yes"))

    def test_run_indeed_normalizes_awaiting_submit_and_loops_locations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = tmp_dir / "applications.csv"
            state_path = tmp_dir / "queue_state.json"
            seen_locs: list[str] = []

            @contextmanager
            def _fake_ctx(**_kwargs):
                yield object(), object()

            def _fake_loop(**kwargs):
                seen_locs.append(kwargs["location"])
                cb = kwargs["on_result"]
                cb({
                    "job_id": f"jk_{kwargs['location']}",
                    "title": "AI Engineer",
                    "company": f"Co_{kwargs['location']}",
                    "url": "https://in.indeed.com/viewjob?jk=12345678",
                    "status": "awaiting_submit",
                    "reason": "step_filled_hand_off",
                })
                return {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "blocked": ""}

            throttle = Throttle(min_delay_sec=0.0, jitter_pct=0.0, max_per_day=50, csv_path=str(csv_path), platform="indeed")
            with patch("scripts.run.get_context", side_effect=_fake_ctx), patch(
                "scripts.run.indeed.apply_from_search_pages",
                side_effect=_fake_loop,
            ):
                counts = run_indeed(
                    config={"indeed": {"queries": ["AI Engineer"], "locations": ["India", "Remote"]}},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=False,
                    limit=10,
                    csv_path=str(csv_path),
                    queue_state_path=str(state_path),
                )
            self.assertEqual(seen_locs, ["India", "Remote"])
            self.assertEqual(counts["awaiting_submit"], 2)
            with csv_path.open("r", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["status"] for r in rows], ["skipped", "skipped"])

    def test_indeed_cooldown_records_and_halts_run_indeed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cd_path = tmp_dir / "indeed_cooldown.txt"
            csv_path = tmp_dir / "applications.csv"
            state_path = tmp_dir / "queue_state.json"

            @contextmanager
            def _fake_ctx(**_kwargs):
                yield object(), object()

            throttle = Throttle(min_delay_sec=0.0, jitter_pct=0.0, max_per_day=50, csv_path=str(csv_path), platform="indeed")
            # Active rate_limited result writes cooldown and halts further locations
            with patch("scripts.run.get_context", side_effect=_fake_ctx), patch(
                "scripts.run.indeed.apply_from_search_pages",
                return_value={"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "blocked": "rate_limited"},
            ) as mock_loop:
                run_indeed(
                    config={"indeed": {"queries": ["AI Engineer"], "locations": ["India", "Remote"]}},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=True,
                    limit=5,
                    csv_path=str(csv_path),
                    queue_state_path=str(state_path),
                    cooldown_path=str(cd_path),
                )
                self.assertEqual(mock_loop.call_count, 1)
                self.assertGreater(indeed_driver.cooldown_remaining(cd_path), 0)

            # Subsequent send=True run must short-circuit without opening browser context
            with patch("scripts.run.get_context", side_effect=AssertionError("should not open Chrome during cooldown")):
                counts = run_indeed(
                    config={"indeed": {"queries": ["AI Engineer"], "location": "India"}},
                    profile={},
                    answers={},
                    throttle=throttle,
                    send=True,
                    limit=5,
                    csv_path=str(csv_path),
                    queue_state_path=str(state_path),
                    cooldown_path=str(cd_path),
                )
                self.assertEqual(counts["submitted"], 0)

    def test_is_config_error_and_rate_limit_halt(self) -> None:
        cfg_page = MagicMock()
        cfg_page.evaluate.return_value = "Something went wrong\nWe're unable to process the application for this job.\nShow configuration error"
        self.assertTrue(indeed_driver._is_config_error(cfg_page))

        ok_page = MagicMock()
        ok_page.evaluate.return_value = "Complete your application\nContinue to contact information"
        self.assertFalse(indeed_driver._is_config_error(ok_page))


@unittest.skipUnless(os.environ.get("MK_BROWSER_TESTS") == "1", "Set MK_BROWSER_TESTS=1 to run real Chromium tests")
class TestIndeedBrowserFixtures(unittest.TestCase):
    def test_nested_smartapply_iframe_and_india_ooc_radio(self) -> None:
        from playwright.sync_api import sync_playwright

        inner_html = (
            "<html><body><form>"
            "<input name='phone' type='tel' value='+91 1, +1 2' />"
            "<input name='location-locality' type='text' />"
            "<fieldset><legend>Are you authorized to work in India without visa sponsorship? *</legend>"
            "<label for='r_yes'><input id='r_yes' type='radio' name='auth' value='yes' />Yes</label>"
            "<label for='r_no'><input id='r_no' type='radio' name='auth' value='no' />No</label>"
            "</fieldset></form></body></html>"
        ).replace('"', "&quot;")
        outer_html = f'<iframe id="indeedapply-modal-preload-1" srcdoc="<iframe title=&quot;Job application form&quot; srcdoc=&quot;{inner_html}&quot;></iframe>"></iframe>'
        overlay_html = f"<html><body><ifl-portal><div style='position:fixed;inset:0;z-index:9999'></div></ifl-portal>{outer_html}</body></html>"

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(overlay_html)
                indeed_driver._dismiss_portal_overlays(page)
                self.assertEqual(page.locator("ifl-portal").count(), 0)
                root = indeed_driver._resolve_apply_root(page)
                ok_unanswered, reason_unanswered = indeed_driver._fill_smartapply_step(
                    root=root,
                    page=page,
                    answer_bank={"Are you legally authorized to work in the country in which you are applying?": "No", "Current location": "Pune, Maharashtra, India"},
                    profile={"country": "India", "city": "Remote", "phone": "+1 407-537-0672"},
                    answers_path=None,
                    listing_url="https://in.indeed.com/viewjob?jk=8e188c0a6e8a262a",
                )
                self.assertFalse(ok_unanswered)
                self.assertIn("unanswered_required_question", reason_unanswered)

                ok, reason = indeed_driver._fill_smartapply_step(
                    root=root,
                    page=page,
                    answer_bank={
                        "Are you authorized to work in India without visa sponsorship? *": "Yes",
                        "Current location": "Pune, Maharashtra, India",
                    },
                    profile={"country": "India", "city": "Remote", "phone": "+1 407-537-0672"},
                    answers_path=None,
                    listing_url="https://in.indeed.com/viewjob?jk=8e188c0a6e8a262a",
                )
                self.assertTrue(ok, reason)
                self.assertEqual(root.locator('input[name="location-locality"]').input_value(), "Pune, Maharashtra, India")
                self.assertTrue(root.locator("#r_yes").is_checked())
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
