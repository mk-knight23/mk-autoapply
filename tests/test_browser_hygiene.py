"""Tests for idle managed Chrome discovery/cleanup (no real Chrome process needed)."""

from __future__ import annotations

import unittest
from unittest import mock

from core.orchestration.browser_hygiene import (
    ManagedBrowser,
    candidate_for_profile,
    close_idle_browsers,
    discover_browsers,
    is_managed_profile,
)


PS = """\
  101 1 20480 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/Users/x/.mk-autoapply-live/user_data --remote-debugging-port=9222
  102 101  5120 /Applications/Google Chrome.app/Contents/Frameworks/Helper --user-data-dir=/Users/x/.mk-autoapply-live/user_data
  201 1 30720 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/Users/x/.mk-autoapply-data/candidates/MK-0002/browser_data/chrome --remote-debugging-port=9223
  202 201 10240 /Applications/Google Chrome.app/Contents/Frameworks/Helper --user-data-dir=/Users/x/.mk-autoapply-data/candidates/MK-0002/browser_data/chrome
  999 1 99999 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/Users/x/Library/Application Support/Google/Chrome
"""


class BrowserHygieneTests(unittest.TestCase):
    def test_candidate_mapping_and_management_filter(self):
        self.assertTrue(is_managed_profile("/Users/x/.mk-autoapply-live/user_data"))
        self.assertTrue(is_managed_profile("/Users/x/.mk-autoapply-data/candidates/MK-0002/browser_data/chrome"))
        self.assertFalse(is_managed_profile("/Users/x/Library/Application Support/Google/Chrome"))
        self.assertEqual(candidate_for_profile("/Users/x/.mk-autoapply-live/user_data"), "MK-0001")
        self.assertEqual(candidate_for_profile("/Users/x/mk-autoapply-data/candidates/MK-0003/browser_data/chrome"), "MK-0003")

    def test_discover_idle_candidate_browser_only(self):
        tabs_by_port = {9222: 3, 9223: 0}
        bosses = discover_browsers(PS, tab_provider=lambda port: tabs_by_port.get(port))
        self.assertEqual(len(bosses), 2)
        owner = next(b for b in bosses if b.candidate == "MK-0001")
        cand = next(b for b in bosses if b.candidate == "MK-0002")
        # personal Chrome pid 999 never appears
        self.assertNotIn(999, [b.main_pid for b in bosses])
        self.assertEqual(owner.open_tabs, 3)
        self.assertFalse(owner.idle_eligible)
        self.assertEqual(cand.open_tabs, 0)
        self.assertTrue(cand.idle_eligible)
        # helper RSS grouped into the profile total
        self.assertEqual(cand.rss_mb, 40.0)

    def test_active_runner_blocks_closing(self):
        ps = PS + "  555 1 1000 /usr/bin/python scripts/run.py --candidate MK-0002 --platform ats --send\n"
        bosses = discover_browsers(ps, tab_provider=lambda port: 0)
        cand = next(b for b in bosses if b.candidate == "MK-0002")
        self.assertTrue(cand.runner_active)
        self.assertFalse(cand.idle_eligible)

    def test_close_dry_run_and_apply_only_for_eligible(self):
        b1 = ManagedBrowser("MK-0001", "/Users/x/.mk-autoapply-live/user_data", 101, 9222, 2500.0, 3, False, False)
        b2 = ManagedBrowser("MK-0002", "/Users/x/.mk-autoapply-data/candidates/MK-0002/browser_data/chrome", 201, 9223, 930.0, 0, False, True)
        killed: list[int] = []
        dry = close_idle_browsers([b1, b2], apply=False)
        self.assertEqual([x["pid"] for x in dry], [201])
        self.assertFalse(dry[0]["closed"])
        applied = close_idle_browsers([b1, b2], apply=True, killer=lambda pid, sig: killed.append(pid), wait_seconds=0)
        self.assertEqual(killed, [201])
        self.assertTrue(applied[0]["closed"])


if __name__ == "__main__":
    unittest.main()
