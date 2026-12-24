"""Chrome-disabled acceptance tests.

Runs the application's browser-selection surfaces with Google Chrome explicitly disabled and
with the whole Chromium family disabled, asserting at the process level that no Google Chrome
process is launched by the tested code paths. Uses an isolated config root; never touches the
live runtime or a real Chrome profile.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.automation import browser_config as bc


def _chrome_process_count() -> int:
    try:
        out = subprocess.run(["pgrep", "-f", "Google Chrome"], capture_output=True, text=True, timeout=5)
    except Exception:
        return 0
    return len([line for line in out.stdout.splitlines() if line.strip()])


class ChromeDisabledAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {
            "MK_BROWSER_CONFIG": str(self.root / "engine_config.json"),
            "MK_TAB_STATE_ROOT": str(self.root),
            "MK_ENGINE_QUALIFICATION": str(self.root / "qualification.json"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in ("MK_BROWSER_MODE", "MK_ALLOW_GOOGLE_CHROME", "MK_ALLOW_CHROMIUM_FAMILY"):
            os.environ.pop(key, None)

    def test_chromium_free_blocks_every_chromium_family_engine(self):
        cfg = bc.set_mode("chromium_free", self.root)
        from core.automation.engine_inventory import engine_rows

        rows = {r["name"]: r for r in engine_rows(self.root, config=cfg)}
        for name in ("chrome_cdp", "playwright_cdp", "playwright_native", "playwright_chromium", "crawl4ai"):
            self.assertFalse(rows[name]["permittedByMode"], name)
        # browserless + independent families stay permitted
        self.assertTrue(rows["official_ats"]["permittedByMode"])
        self.assertTrue(rows["firefox"]["permittedByMode"])
        self.assertTrue(rows["webkit"]["permittedByMode"])
        self.assertTrue(rows["lightpanda"]["permittedByMode"])

    def test_no_google_chrome_blocks_only_chrome(self):
        cfg = bc.set_mode("no_google_chrome", self.root)
        from core.automation.engine_inventory import engine_rows

        rows = {r["name"]: r for r in engine_rows(self.root, config=cfg)}
        self.assertFalse(rows["chrome_cdp"]["permittedByMode"])
        self.assertFalse(rows["playwright_cdp"]["permittedByMode"])
        self.assertTrue(rows["playwright_native"]["permittedByMode"])

    def test_ensure_chrome_open_refused_when_mode_forbids_chrome(self):
        from core.common import browser as browser_mod

        bc.set_mode("chromium_free", self.root)
        with mock.patch.object(browser_mod, "is_chrome_running", return_value=False):
            with self.assertRaises(RuntimeError) as cm:
                browser_mod.ensure_chrome_open(profile_dir=str(self.root / "user_data"), port=9222)
        self.assertIn("mode_chromium_free", str(cm.exception))

    def test_get_context_refuses_to_launch_chrome_in_chromium_free_mode(self):
        from core.common.browser import get_context

        bc.set_mode("chromium_free", self.root)
        before = _chrome_process_count()
        with mock.patch("core.common.browser.is_chrome_running", return_value=False):
            with self.assertRaises(RuntimeError):
                with get_context(profile_dir=str(self.root / "user_data"), port=9222):
                    pass
        self.assertEqual(_chrome_process_count(), before)

    def test_router_has_no_compatible_engine_for_applications_when_chromium_free(self):
        from core.automation.capabilities import TASK_PREPARE
        from core.automation.router import AutomationRouter

        cfg = bc.set_mode("chromium_free", self.root)
        router = AutomationRouter(browser_config=cfg)
        d = router.route(TASK_PREPARE, {"candidate_id": "MK-0001"})
        self.assertEqual(d.engine, "human_review")
        self.assertIn("NO_COMPATIBLE_ENGINE", d.reason)
        self.assertTrue(d.recommended_action)

    def test_discovery_routing_runs_browserless_without_chrome_process(self):
        from core.automation.capabilities import TASK_DISCOVER
        from core.automation.router import AutomationRouter

        cfg = bc.set_mode("chromium_free", self.root)
        router = AutomationRouter(browser_config=cfg)
        before = _chrome_process_count()
        d = router.route(TASK_DISCOVER)
        self.assertIn(d.engine, {"official_ats", "httpx", "scrapling", "human_review", "lightpanda"})
        self.assertNotIn(d.engine, {"playwright_cdp", "chrome_cdp", "playwright_native", "playwright_chromium"})
        self.assertEqual(_chrome_process_count(), before)

    def test_disabled_engine_is_never_used_by_fallback(self):
        from core.discovery import browser_fallback as bfb

        cfg = bc.set_mode("auto", self.root)
        cfg = bc.set_engine_enabled("lightpanda", False, self.root)
        # chrome_only mode also blocks lightweight engines entirely
        cfg = bc.set_mode("chrome_only", self.root)
        manager = mock.Mock()
        rep = bfb.run_browser_fallback(manager, boards=[{"ats": "greenhouse", "slug": "x"}],
                                       root=self.root, config=cfg)
        self.assertFalse(rep["enabled"])
        manager.discover.assert_not_called()

    def test_missing_browser_binary_reports_not_installed(self):
        from core.automation.registry import EngineRegistry

        reg = EngineRegistry(probes={"firefox": lambda: (False, "browser_binary_missing:firefox")},
                             browser_config=bc.load_browser_config(self.root), config_root=self.root)
        st = reg.status("firefox")
        self.assertFalse(st.installed)
        self.assertEqual(st.qualification, "NOT_INSTALLED")

    def test_invalid_config_rolls_back_to_valid_mode(self):
        path = bc.config_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"mode": "chromium_free"}', encoding="utf-8")
        self.assertEqual(bc.load_browser_config(self.root)["mode"], "chromium_free")
        # corrupt the file: loader returns validated defaults instead of crashing routes
        path.write_text("not-json", encoding="utf-8")
        cfg = bc.load_browser_config(self.root)
        self.assertEqual(cfg["mode"], "auto")
        from core.automation.router import AutomationRouter

        d = AutomationRouter(browser_config=cfg).route("discover")
        self.assertTrue(d.engine)
        # restore works from a snapshot taken before the invalid edit
        bc.set_mode("chromium_free", self.root)
        bc.set_mode("no_google_chrome", self.root)
        self.assertEqual(bc.restore_previous(self.root)["mode"], "chromium_free")

    def test_chrome_only_mode_falls_back_to_browserless_not_lightweight(self):
        from core.automation.router import AutomationRouter
        from core.automation.registry import EngineRegistry
        from core.automation.capabilities import TASK_DISCOVER

        cfg = bc.set_mode("chrome_only", self.root)
        probes = {
            "official_ats": lambda: (False, "no"),
            "httpx": lambda: (False, "no"),
            "scrapling": lambda: (True, "ok"),
            "lightpanda": lambda: (True, "ok"),
        }
        reg = EngineRegistry(probes=probes, browser_config=cfg, config_root=self.root)
        d = AutomationRouter(engines=reg, browser_config=cfg).route(TASK_DISCOVER)
        self.assertEqual(d.engine, "scrapling")


if __name__ == "__main__":
    unittest.main()
