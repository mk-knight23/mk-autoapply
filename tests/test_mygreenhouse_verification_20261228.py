"""Tests for the MyGreenhouse email-verification wall skip memory."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.platforms.mygreenhouse import driver
from core.platforms.mygreenhouse.driver import (
    apply_to_job,
    email_verification_skip_active,
    record_email_verification_wall,
)

BOARD_URL = "https://my.greenhouse.io/jobs/acmecorp/123456"
BOARD_KEY = "acmecorp"
REASON = "greenhouse_email_verification_required"
WALL_BODY = "Enter the verification code we sent to your email to continue."


class _StubLocator:
    def __init__(self, count_val: int = 0, text: str = "", visible: bool = False):
        self._count = count_val
        self._text = text
        self._visible = visible

    @property
    def first(self):
        return self

    @property
    def last(self):
        return self

    def count(self) -> int:
        return self._count

    def is_visible(self) -> bool:
        return self._visible

    def inner_text(self) -> str:
        return self._text

    def locator(self, _sel: str):
        return _StubLocator(0)

    def get_attribute(self, _name: str):
        return None


def _fake_wall_page(body_text: str = WALL_BODY) -> MagicMock:
    page = MagicMock()
    page.url = BOARD_URL

    def _loc(sel: str):
        if sel == "body":
            return _StubLocator(1, body_text, True)
        if sel == "form#application-form":
            return _StubLocator(1, "", True)
        return _StubLocator(0)

    page.locator.side_effect = _loc
    return page


def _run_apply(page: MagicMock, *, fill_mock: MagicMock | None = None) -> dict:
    submit_btn = MagicMock()
    baseline = SimpleNamespace(
        baseline_available=True,
        old_path="/jobs/acmecorp/123456",
        previous_matches=set(),
    )
    patches = [
        patch.object(driver, "company_guard_reason", return_value=""),
        patch.object(driver, "is_blocked", return_value=False),
        patch.object(driver, "is_logged_in", return_value=True),
        patch.object(driver, "_dismiss_mygreenhouse_cookie", return_value=None),
        patch.object(driver, "_fill_mygreenhouse_identity", return_value=None),
        patch.object(driver, "select_resume_for_job", return_value=""),
        patch.object(driver, "fill_form_fields", new=fill_mock or MagicMock(return_value=(True, 2, ""))),
        patch.object(driver, "find_visible_submit_button", return_value=submit_btn),
        patch.object(driver, "capture_submission_baseline", return_value=baseline),
        patch.object(driver.evidence, "save_submission_evidence", return_value=None),
    ]
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9]:
        return apply_to_job(
            page=page,
            job={"url": BOARD_URL, "company": "Acme"},
            answer_bank={},
            profile={"firstName": "Jane", "lastName": "Doe", "email": "jane@example.com"},
            send=True,
        )


class TestMyGreenhouseVerificationMemory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self._tmp.name) / "logs" / "ats_email_verification.json"
        self._env = patch.dict(os.environ, {"MK_VERIFICATION_SKIP_PATH": str(self.state_path)})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_marker_written_on_detection(self) -> None:
        result = _run_apply(_fake_wall_page())
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], REASON)
        self.assertEqual(result["url"], BOARD_URL)
        self.assertGreater(result["filled"], 0)
        self.assertTrue(self.state_path.exists())
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        entry = data["companies"][BOARD_KEY]
        self.assertEqual(entry["slug"], BOARD_KEY)
        self.assertEqual(entry["reason"], REASON)
        self.assertAlmostEqual(float(entry["recorded_at"]), time.time(), delta=60)
        # No leftover temp files from the atomic write.
        leftovers = [p.name for p in self.state_path.parent.iterdir() if ".tmp" in p.name]
        self.assertEqual(leftovers, [])

    def test_early_skip_on_next_call_does_not_fill(self) -> None:
        # First call hits the wall and persists the marker.
        first = _run_apply(_fake_wall_page())
        self.assertEqual(first["reason"], REASON)
        self.assertTrue(self.state_path.exists())

        # Second call for the same board must short-circuit before navigation/filling.
        page2 = MagicMock()
        fill_mock = MagicMock(side_effect=AssertionError("form fill must not run while marked"))
        with patch.object(driver, "company_guard_reason", side_effect=AssertionError("guard must not run")), \
                patch.object(driver, "fill_form_fields", new=fill_mock):
            res = apply_to_job(
                page=page2,
                job={"url": BOARD_URL, "company": "Acme"},
                answer_bank={},
                profile={"firstName": "Jane", "lastName": "Doe", "email": "jane@example.com"},
                send=True,
            )
        page2.goto.assert_not_called()
        fill_mock.assert_not_called()
        self.assertEqual(
            res,
            {"status": "skipped", "reason": REASON, "url": BOARD_URL, "filled": 0},
        )

        # A different board on the same state file is unaffected.
        self.assertFalse(email_verification_skip_active("otherboard"))

    def test_ttl_expiry_allows_retry(self) -> None:
        stale_ts = time.time() - driver.VERIFICATION_SKIP_TTL_SEC - 3600
        record_email_verification_wall(BOARD_KEY, now=stale_ts)
        self.assertTrue(self.state_path.exists())
        self.assertFalse(email_verification_skip_active(BOARD_KEY, now=time.time()))

        page = _fake_wall_page()
        result = _run_apply(page)
        page.goto.assert_called_once()
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], REASON)
        # The marker was refreshed and is active again.
        self.assertTrue(email_verification_skip_active(BOARD_KEY, now=time.time()))
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertAlmostEqual(float(data["companies"][BOARD_KEY]["recorded_at"]), time.time(), delta=60)

    def test_corrupt_and_missing_state_tolerated(self) -> None:
        # Missing file: not marked, and record creates it.
        self.assertFalse(self.state_path.exists())
        self.assertFalse(email_verification_skip_active(BOARD_KEY))
        record_email_verification_wall(BOARD_KEY)
        self.assertTrue(email_verification_skip_active(BOARD_KEY))

        # Corrupt JSON: treated as unmarked and subsequently repaired on write.
        self.state_path.write_text("{not valid json", encoding="utf-8")
        self.assertFalse(email_verification_skip_active(BOARD_KEY))
        result = _run_apply(_fake_wall_page())
        self.assertEqual(result["reason"], REASON)
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIn(BOARD_KEY, data["companies"])

        # Wrong shape: tolerated too.
        self.state_path.write_text(json.dumps({"companies": ["bad"]}), encoding="utf-8")
        self.assertFalse(email_verification_skip_active(BOARD_KEY))
        # Entry with bogus timestamp: tolerated.
        self.state_path.write_text(
            json.dumps({"version": 1, "companies": {BOARD_KEY: {"recorded_at": "yesterday"}}}),
            encoding="utf-8",
        )
        self.assertFalse(email_verification_skip_active(BOARD_KEY))


if __name__ == "__main__":
    unittest.main()
