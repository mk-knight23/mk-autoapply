"""Tests for scripts/ops/browser_manager.py (classification, cleanup report, CLI helpers)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.ops import browser_manager as bm


class ClassificationTests(unittest.TestCase):
    def test_registered_target_uses_registry_state(self):
        reg = {"t1": {"candidate": "MK-0001", "state": "IDLE", "purpose": "application",
                      "platform": "greenhouse", "owner": "", "created_at": 100.0}}
        row = bm._classify_live_target(
            {"id": "t1", "url": "https://boards.greenhouse.io/acme/jobs/1?token=x", "title": "Job"}, reg, 150.0)
        self.assertEqual(row["classification"], "managed:IDLE")
        self.assertTrue(row["registered"])
        self.assertEqual(row["url"], "https://boards.greenhouse.io/acme/jobs/1")
        self.assertEqual(row["ageSec"], 50.0)

    def test_unregistered_targets_are_never_claimed(self):
        cases = [
            ("about:blank", "blank_unregistered"),
            ("https://boards.greenhouse.io/acme/jobs/1", "automation_unregistered_needs_review"),
            ("https://mail.google.com/mail/u/0", "profile_or_personal"),
            ("https://example.org/page", "unknown_or_personal"),
        ]
        for url, expected in cases:
            row = bm._classify_live_target({"id": "x", "url": url, "title": ""}, {}, 100.0)
            self.assertFalse(row["registered"])
            self.assertEqual(row["classification"], expected, url)


class CleanupCommandTests(unittest.TestCase):
    def test_repair_dry_run_and_unavailable_browser_preserve_registry(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("playwright.sync_api.sync_playwright") as playwright:
            args = ["repair", "--root", tmp, "--json"]
            self.assertEqual(bm.main(args), 0)
            playwright.assert_not_called()
            playwright.side_effect = RuntimeError("offline")
            with mock.patch.object(bm.TabManager, "repair_registry", return_value={"applied": False}) as repair:
                self.assertEqual(bm.main([*args, "--apply"]), 1)
                repair.assert_called_once_with(apply=False)

    def test_cleanup_dry_run_reports_without_closing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(bm, "cdp_list_targets", return_value=[]), \
                    mock.patch.object(bm, "chrome_memory_mb", return_value=0.0):
                rc = bm.main(["cleanup", "--dry-run", "--root", tmp, "--json"])
            self.assertEqual(rc, 0)

    def test_status_json_on_empty_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(bm, "cdp_list_targets", return_value=[]), \
                    mock.patch.object(bm, "chrome_memory_mb", return_value=0.0):
                rc = bm.main(["status", "--root", tmp, "--json"])
            self.assertEqual(rc, 0)

    def test_cleanup_apply_closes_completed_registry_tab(self):
        from core.browser.tab_manager import TabManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = TabManager(Path(tmp), candidate="MK-0001", port=9321)
            tid = mgr.register_tab(None, kind="application", url="https://jobs.lever.co/a/1", target_id="tgt-1")
            mgr.mark_completed(tid)
            closed_via_cdp: list[str] = []

            def fake_cdp_close(port, target_id, timeout=2.0):
                closed_via_cdp.append(target_id)
                return True

            with mock.patch.object(bm, "cdp_list_targets", return_value=[]), \
                    mock.patch.object(bm, "chrome_memory_mb", return_value=0.0), \
                    mock.patch("core.browser.tab_manager._cdp_close_target", side_effect=fake_cdp_close):
                rc = bm.main(["cleanup", "--apply", "--root", tmp, "--candidate", "MK-0001",
                              "--port", "9321", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(closed_via_cdp, ["tgt-1"])

    def test_doctor_reports_unreachable_cdp(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = bm.main(["doctor", "--root", tmp, "--port", "9", "--json"])
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
