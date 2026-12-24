"""Tests for browser operating modes, engine enable/disable controls and rollback."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.automation import browser_config as bc
from core.automation.capabilities import TASK_DISCOVER, TASK_PREPARE, TASK_SUBMIT
from core.automation.registry import EngineRegistry
from core.automation.router import AutomationRouter


def _probes(available: dict[str, bool]):
    def make(name: str):
        return lambda: (available.get(name, False), "ok" if available.get(name) else f"{name}_unavailable")

    return {name: make(name) for name in available}


class BrowserConfigTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"MK_BROWSER_CONFIG": str(self.root / "engine_config.json")})
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in ("MK_BROWSER_MODE", "MK_ALLOW_GOOGLE_CHROME", "MK_ALLOW_CHROMIUM_FAMILY", "MK_ENGINE_QUALIFICATION"):
            os.environ.pop(key, None)
        # isolate qualification file to the temp dir
        os.environ["MK_ENGINE_QUALIFICATION"] = str(self.root / "qualification.json")
        os.environ["MK_TAB_STATE_ROOT"] = str(self.root)


class ConfigStorageTests(BrowserConfigTestBase):
    def test_defaults_are_auto_with_chrome_allowed(self):
        cfg = bc.load_browser_config(self.root)
        self.assertEqual(cfg["mode"], "auto")
        self.assertTrue(cfg["allow_google_chrome"])
        self.assertTrue(cfg["allow_chromium_family"])

    def test_invalid_mode_in_file_falls_back_with_error(self):
        path = bc.config_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mode": "turbo"}), encoding="utf-8")
        cfg = bc.load_browser_config(self.root)
        self.assertEqual(cfg["mode"], "auto")
        self.assertIn("invalid_mode:turbo", cfg["config_errors"])

    def test_set_mode_persists_and_rolls_back(self):
        bc.set_mode("no_google_chrome", self.root)
        bc.set_mode("chromium_free", self.root)
        self.assertEqual(bc.load_browser_config(self.root)["mode"], "chromium_free")
        cfg = bc.restore_previous(self.root)
        self.assertEqual(cfg["mode"], "no_google_chrome")
        cfg = bc.restore_previous(self.root)
        self.assertEqual(cfg["mode"], "auto")
        with self.assertRaises(ValueError):
            bc.restore_previous(self.root)

    def test_invalid_mode_raises(self):
        with self.assertRaises(ValueError):
            bc.set_mode("warp", self.root)

    def test_engine_disable_and_family_restriction(self):
        bc.set_engine_enabled("lightpanda", False, self.root)
        cfg = bc.set_family_restriction(allow_google_chrome=False, root=self.root)
        self.assertEqual(cfg["engines"]["lightpanda"]["enabled"], False)
        self.assertFalse(cfg["allow_google_chrome"])
        self.assertEqual(bc.set_engine_enabled("lightpanda", True, self.root)["engines"]["lightpanda"]["enabled"], True)

    def test_env_override_does_not_overwrite_file(self):
        bc.set_mode("auto", self.root)
        with mock.patch.dict(os.environ, {"MK_BROWSER_MODE": "eco"}):
            cfg = bc.load_browser_config(self.root)
        self.assertEqual(cfg["mode"], "eco")
        self.assertEqual(bc.load_browser_config(self.root)["mode"], "auto")

    def test_family_dependency_report(self):
        cfg = bc.set_mode("chromium_free", self.root)
        fam = bc.family_dependency_report(cfg)["families_permitted"]
        self.assertFalse(fam[bc.GOOGLE_CHROME])
        self.assertFalse(fam[bc.CHROMIUM])
        self.assertTrue(fam[bc.LIGHTWEIGHT])
        self.assertTrue(fam[bc.FIREFOX])
        self.assertTrue(fam[bc.WEBKIT])
        self.assertTrue(fam[bc.BROWSERLESS])


class ModeResolutionTests(BrowserConfigTestBase):
    def test_chromium_free_blocks_chrome_and_chromium_but_allows_browserless(self):
        cfg = bc.load_browser_config(self.root)
        cfg["mode"] = "chromium_free"
        for engine in ("chrome_cdp", "playwright_cdp", "playwright_native", "playwright_chromium", "crawl4ai"):
            ok, why = bc.engine_permitted(engine, cfg, workflow=bc.WORKFLOW_DISCOVERY)
            self.assertFalse(ok, engine)
            self.assertEqual(why, "mode_chromium_free")
        for engine in ("official_ats", "httpx", "scrapling"):
            self.assertTrue(bc.engine_permitted(engine, cfg, workflow=bc.WORKFLOW_DISCOVERY)[0], engine)

    def test_no_google_chrome_blocks_only_chrome(self):
        cfg = bc.load_browser_config(self.root)
        cfg["mode"] = "no_google_chrome"
        self.assertFalse(bc.engine_permitted("playwright_cdp", cfg, workflow=bc.WORKFLOW_DISCOVERY)[0])
        ok, why = bc.engine_permitted("playwright_native", cfg, workflow=bc.WORKFLOW_DISCOVERY)
        self.assertTrue(ok, why)
        self.assertTrue(bc.engine_permitted("chrome_cdp", cfg)[1] == "mode_no_google_chrome")

    def test_chrome_only_blocks_lightweight_and_firefox(self):
        cfg = bc.load_browser_config(self.root)
        cfg["mode"] = "chrome_only"
        ok, why = bc.engine_permitted("lightpanda", cfg, workflow=bc.WORKFLOW_DISCOVERY)
        self.assertFalse(ok)
        self.assertEqual(why, "mode_chrome_only")
        self.assertFalse(bc.engine_permitted("firefox", cfg, workflow=bc.WORKFLOW_DISCOVERY)[0])
        self.assertTrue(bc.engine_permitted("official_ats", cfg, workflow=bc.WORKFLOW_DISCOVERY)[0])
        self.assertTrue(bc.engine_permitted("playwright_cdp", cfg, workflow=bc.WORKFLOW_DISCOVERY)[0])

    def test_scope_blocks_application_work_for_discovery_only_engine(self):
        cfg = bc.load_browser_config(self.root)
        # promote lightpanda discovery-only in the isolated qualification file
        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(
            json.dumps({"lightpanda": {"status": "promoted", "version": "1.0.10", "scope": "discovery_only"}}),
            encoding="utf-8")
        self.assertTrue(bc.engine_permitted("lightpanda", cfg, workflow=bc.WORKFLOW_DISCOVERY)[0])
        ok, why = bc.engine_permitted("lightpanda", cfg, workflow=bc.WORKFLOW_SUBMISSION)
        self.assertFalse(ok)
        self.assertIn("scope_discovery_only", why)

    def test_benchmark_required_engine_not_permitted_without_promotion(self):
        cfg = bc.load_browser_config(self.root)
        ok, why = bc.engine_permitted("obscura", cfg, workflow=bc.WORKFLOW_DISCOVERY)
        self.assertFalse(ok)
        self.assertEqual(why, "scope_benchmark_required")
        cfg["mode"] = "experimental"
        self.assertTrue(bc.engine_permitted("obscura", cfg, workflow=bc.WORKFLOW_DISCOVERY)[0])

    def test_disabled_engine_refused(self):
        bc.set_engine_enabled("lightpanda", False, self.root)
        cfg = bc.load_browser_config(self.root)
        ok, why = bc.engine_permitted("lightpanda", cfg, workflow=bc.WORKFLOW_DISCOVERY)
        self.assertFalse(ok)
        self.assertEqual(why, "disabled_by_config")


class RouterModeTests(BrowserConfigTestBase):
    def setUp(self) -> None:
        super().setUp()
        # promoted qualification entries for the engines used in these routing tests
        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(json.dumps({
            "lightpanda": {"status": "promoted", "version": "1.0.10", "scope": "discovery_only"},
            "obscura": {"status": "promoted", "version": "0.2.9", "scope": "inspection_only"},
            "moli": {"status": "promoted", "version": "1.1.35", "scope": "discovery_only"},
            "firefox": {"status": "promoted", "version": "playwright", "scope": "discovery_only"},
            "webkit": {"status": "promoted", "version": "playwright", "scope": "discovery_only"},
        }), encoding="utf-8")

    def _router(self, available: dict[str, bool]):
        cfg = bc.load_browser_config(self.root)
        engines = EngineRegistry(probes=_probes(available), browser_config=cfg)
        return AutomationRouter(engines=engines, browser_config=cfg)

    def _available(self):
        return {"official_ats": True, "httpx": True, "scrapling": True, "lightpanda": True,
                "obscura": True, "moli": True, "firefox": True, "webkit": True,
                "playwright_native": True, "playwright_cdp": True, "playwright_chromium": True,
                "firecrawl": True, "selenium": True}

    def test_no_google_chrome_prefers_lightweight_for_discovery(self):
        cfg = bc.set_mode("no_google_chrome", self.root)
        engines = EngineRegistry(probes=_probes(self._available()), browser_config=cfg)
        router = AutomationRouter(engines=engines, browser_config=cfg)
        d = router.route(TASK_DISCOVER)
        self.assertEqual(d.engine, "official_ats")  # browserless first
        self.assertEqual(d.mode, "no_google_chrome")
        d2 = router.route("application_preparation", {"workflow": bc.WORKFLOW_RENDERING})
        self.assertNotIn(d2.engine, {"playwright_cdp", "chrome_cdp"})

    def test_chromium_free_never_returns_chrome_or_chromium(self):
        cfg = bc.set_mode("chromium_free", self.root)
        engines = EngineRegistry(probes=_probes(self._available()), browser_config=cfg)
        router = AutomationRouter(engines=engines, browser_config=cfg)
        d = router.route(TASK_DISCOVER)
        self.assertEqual(d.engine, "official_ats")
        d2 = router.route(TASK_PREPARE, {"candidate_id": "MK-0001"})
        self.assertEqual(d2.engine, "human_review")
        self.assertIn("NO_COMPATIBLE_ENGINE", d2.reason)
        self.assertEqual(d2.missing_capability, "application_preparation")
        self.assertIn("browser_modes.py", d2.recommended_action)

    def test_chrome_only_ignores_lightweight(self):
        cfg = bc.set_mode("chrome_only", self.root)
        engines = EngineRegistry(probes=_probes(self._available()), browser_config=cfg)
        router = AutomationRouter(engines=engines, browser_config=cfg)
        d = router.route(TASK_DISCOVER)
        self.assertEqual(d.engine, "official_ats")
        # with only lightweight engines marked available, chrome_only yields NO_COMPATIBLE_ENGINE
        cfg2 = bc.load_browser_config(self.root)
        engines2 = EngineRegistry(probes=_probes({"lightpanda": True, "httpx": True}), browser_config=cfg2)
        router2 = AutomationRouter(engines=engines2, browser_config=cfg2)
        d2 = router2.route(TASK_DISCOVER)
        self.assertEqual(d2.engine, "httpx")

    def test_manual_preference_reorders_priority(self):
        cfg = bc.load_browser_config(self.root)
        cfg["preferences"] = {bc.WORKFLOW_DISCOVERY: ["lightpanda"]}
        engines = EngineRegistry(probes=_probes(self._available()), browser_config=cfg)
        router = AutomationRouter(engines=engines, browser_config=cfg)
        d = router.route(TASK_DISCOVER)
        self.assertEqual(d.engine, "lightpanda")

    def test_router_does_not_route_disabled_engine(self):
        bc.set_engine_enabled("lightpanda", False, self.root)
        bc.set_engine_enabled("obscura", False, self.root)
        bc.set_engine_enabled("moli", False, self.root)
        cfg = bc.load_browser_config(self.root)
        engines = EngineRegistry(probes=_probes(self._available()), browser_config=cfg)
        router = AutomationRouter(engines=engines, browser_config=cfg)
        d = router.route(TASK_DISCOVER)
        self.assertNotIn(d.engine, {"lightpanda", "obscura", "moli"})


class RegistryStateTests(BrowserConfigTestBase):
    def _registry(self, available: dict[str, bool], cfg=None):
        return EngineRegistry(probes=_probes(available), browser_config=cfg or bc.load_browser_config(self.root),
                              config_root=self.root)

    def test_disabled_engine_reports_disabled_by_config(self):
        bc.set_engine_enabled("lightpanda", False, self.root)
        cfg = bc.load_browser_config(self.root)
        reg = self._registry({"lightpanda": True}, cfg)
        st = reg.status("lightpanda")
        self.assertTrue(st.installed)
        self.assertFalse(st.available)
        self.assertEqual(st.reason, "disabled_by_config")
        self.assertEqual(st.qualification, "DISABLED")

    def test_qualification_states_from_qualification_file(self):
        Path(os.environ["MK_ENGINE_QUALIFICATION"]).write_text(
            json.dumps({"lightpanda": {"status": "promoted", "scope": "discovery_only"},
                        "moli": {"status": "quarantined"}}), encoding="utf-8")
        cfg = bc.load_browser_config(self.root)
        reg = self._registry({"lightpanda": True, "moli": True, "obscura": True}, cfg)
        self.assertEqual(reg.status("lightpanda").qualification, "DISCOVERY_ONLY")
        self.assertEqual(reg.status("obscura").qualification, "BENCHMARK_REQUIRED")
        self.assertEqual(reg.status("moli").qualification, "QUARANTINED")
        st = reg.status("obscura")
        self.assertFalse(st.available)  # benchmark_required gate

    def test_inventory_rows_expose_operations_and_metrics(self):
        from core.automation.engine_inventory import engine_rows

        cfg = bc.set_mode("chromium_free", self.root)
        rows = engine_rows(self.root, config=cfg)
        by_name = {r["name"]: r for r in rows}
        self.assertTrue(by_name["lightpanda"]["supportedOperations"]["discovery"])
        self.assertFalse(by_name["lightpanda"]["supportedOperations"]["final_submission"])
        self.assertFalse(by_name["chrome_cdp"]["permittedByMode"])
        self.assertEqual(by_name["chrome_cdp"]["restriction"], "mode_chromium_free")
        self.assertTrue(by_name["official_ats"]["supportedOperations"]["discovery"])
        for row in rows:
            self.assertNotIn("/Users/", row["executable"])  # basename only, never a full private path
            self.assertIn("tasksProcessed", row)


if __name__ == "__main__":
    unittest.main()
