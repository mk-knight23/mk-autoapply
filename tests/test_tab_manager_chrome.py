"""Opt-in real-Chromium integration test for the tab manager (MK_BROWSER_TESTS=1).

Launches a dedicated temporary Chrome (profile + CDP port outside the live campaign),
verifies tab registration, reuse of the warm idle tab, watchdog cleanup and shutdown.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from core.browser.tab_manager import TabManager, cdp_list_targets

RUN = os.environ.get("MK_BROWSER_TESTS", "") == "1"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "discovery" / "board_v1.html"


@unittest.skipUnless(RUN, "set MK_BROWSER_TESTS=1 to run real-Chrome tab manager test")
class TabManagerChromeIntegrationTests(unittest.TestCase):
    def test_register_reuse_and_watchdog_cleanup(self):
        from core.common.browser import ensure_chrome_open, get_context

        port = 9333
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "profile"
            env = {"MK_TAB_STATE_ROOT": str(root), "MK_CDP_PORT": str(port), "MK_CANDIDATE": "MK-TEST"}
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                import core.browser.tab_manager as tm

                tm._MANAGERS.clear()
                ensure_chrome_open(profile_dir=str(profile), port=port)
                try:
                    url = FIXTURE.as_uri()
                    with get_context(profile_dir=str(profile), port=port, tab_domain="fixtures") as (ctx, page):
                        page.goto(url)
                        self.assertIn("board_v1", page.url)
                    mgr = TabManager(root, candidate="MK-TEST", port=port)
                    rows = mgr.list_tabs()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["state"], "IDLE")
                    warm_id = rows[0]["tab_id"]
                    live_after_first = len(cdp_list_targets(port))
                    self.assertGreaterEqual(live_after_first, 1)

                    # second context with same domain reuses the warm idle tab
                    with get_context(profile_dir=str(profile), port=port, tab_domain="fixtures") as (ctx2, page2):
                        self.assertEqual(page2.url, url)
                    stats = mgr.get_tab_statistics()
                    self.assertGreaterEqual(stats["counters"]["reused_total"], 1)
                    self.assertEqual(mgr.list_tabs()[0]["tab_id"], warm_id)

                    # watchdog closes the idle reusable tab after the timeout
                    before = len(cdp_list_targets(port))
                    rep = mgr.watchdog_sweep(now=time.time() + 10_000, apply=True)
                    self.assertIn(warm_id, rep["closed"])
                    time.sleep(0.8)
                    after = len(cdp_list_targets(port))
                    self.assertLessEqual(after, before)
                    self.assertEqual([r for r in mgr.list_tabs() if r["state"] != "CLOSED"], [])
                finally:
                    # shut down ONLY the temporary test Chrome bound to this profile/port
                    import psutil

                    for proc in psutil.process_iter(["pid", "cmdline"]):
                        try:
                            cmd = " ".join(proc.info.get("cmdline") or [])
                        except Exception:
                            continue
                        if f"--remote-debugging-port={port}" in cmd and str(profile) in cmd:
                            for child in proc.children(recursive=True):
                                try:
                                    child.terminate()
                                except Exception:
                                    pass
                            try:
                                proc.terminate()
                                proc.wait(timeout=5)
                            except Exception:
                                try:
                                    proc.kill()
                                except Exception:
                                    pass


if __name__ == "__main__":
    unittest.main()
