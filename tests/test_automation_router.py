"""Tests for the unified automation router and engine registry."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.automation.capabilities import TASK_DISCOVER, TASK_PREPARE, TASK_SUBMIT
from core.automation.policies import may_fallback
from core.automation.registry import EngineRegistry
from core.automation.router import AutomationRouter


def _probes(available: dict[str, bool]):
    def make(name: str):
        return lambda: (available.get(name, False), "ok" if available.get(name) else f"{name}_unavailable")

    return {name: make(name) for name in available}


class RouterTests(unittest.TestCase):
    def _router(self, available: dict[str, bool], providers=None, log=None):
        engines = EngineRegistry(probes=_probes(available), provider_registry=providers)
        return AutomationRouter(engines=engines, decision_log=log)

    def test_discovery_prefers_browserless_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "decisions.jsonl"
            router = self._router(
                {"official_ats": True, "httpx": True, "scrapling": True, "playwright_native": True, "playwright_cdp": False},
                log=log,
            )
            d = router.route(TASK_DISCOVER, {"candidate_id": "MK-0003"})
            self.assertEqual(d.engine, "official_ats")
            self.assertIn("official_ats:ok", d.reason)
            self.assertTrue(log.is_file())
            row = json.loads(log.read_text().strip().splitlines()[-1])
            self.assertEqual(row["engine"], "official_ats")
            self.assertNotIn("profile", row["context"])

    def test_discovery_falls_to_httpx_then_scrapling(self):
        router = self._router({"official_ats": False, "httpx": True, "scrapling": True})
        self.assertEqual(router.route(TASK_DISCOVER).engine, "httpx")
        router2 = self._router({"official_ats": False, "httpx": False, "scrapling": True})
        self.assertEqual(router2.route(TASK_DISCOVER).engine, "scrapling")

    def test_browser_and_external_constraints(self):
        router = self._router({"official_ats": False, "httpx": False, "scrapling": False, "playwright_cdp": True, "firecrawl": True})
        # browser not allowed -> no playwright; external not allowed -> no firecrawl -> human review
        d = router.route(TASK_DISCOVER, {"candidate_id": "MK-0001", "browser_allowed": False, "external_allowed": False})
        self.assertEqual(d.engine, "human_review")
        self.assertIn("browser_not_allowed", d.reason)
        self.assertIn("external_provider_not_allowed", d.reason)
        # memory pressure blocks browsers
        d2 = router.route(TASK_DISCOVER, {"candidate_id": "MK-0001", "memory_pressure": "red", "external_allowed": True})
        self.assertEqual(d2.engine, "firecrawl")
        # cdp requires candidate ownership
        d3 = router.route(TASK_DISCOVER, {"browser_allowed": True})
        self.assertEqual(d3.engine, "human_review")
        self.assertIn("candidate_ownership_required", d3.reason)

    def test_application_route_priority(self):
        base = {"candidate_id": "MK-0003", "live_submission_allowed": True, "browser_allowed": True}
        r1 = self._router({"playwright_native": True, "playwright_cdp": False})
        d = r1.route(TASK_PREPARE, {**base, "platform_driver_available": True})
        self.assertEqual(d.engine, "verified_driver")
        d2 = r1.route(TASK_PREPARE, base)
        self.assertEqual(d2.engine, "playwright_native")
        r2 = self._router({"playwright_native": False, "playwright_cdp": True})
        self.assertEqual(r2.route(TASK_PREPARE, base).engine, "playwright_cdp")
        r3 = self._router({"playwright_native": False, "playwright_cdp": False})
        self.assertEqual(r3.route(TASK_PREPARE, base).engine, "human_review")

    def test_submit_requires_authorization(self):
        router = self._router({"playwright_native": True})
        d = router.route(TASK_SUBMIT, {"candidate_id": "MK-0002", "live_submission_allowed": False, "browser_allowed": True})
        self.assertEqual(d.engine, "human_review")
        self.assertEqual(d.reason, "live_submission_not_authorized")
        self.assertTrue(d.irreversible)
        d2 = router.route(TASK_SUBMIT, {"candidate_id": "MK-0002", "live_submission_allowed": True, "browser_allowed": True})
        self.assertEqual(d2.engine, "playwright_native")

    def test_fallback_rules(self):
        router = self._router({"official_ats": False, "httpx": True, "scrapling": True})
        decision = router.route(TASK_DISCOVER)
        self.assertEqual(decision.engine, "httpx")
        nxt, why = router.fallback(decision, "timeout")
        self.assertIsNotNone(nxt)
        self.assertEqual(nxt.engine, "scrapling")
        self.assertEqual(why, "fell_back")
        # restriction categories never fall back
        for cat in ("captcha", "rate_limit", "access_restricted", "auth_wall", "bot_wall"):
            refused, reason = router.fallback(decision, cat)
            self.assertIsNone(refused, cat)
            self.assertIn("restriction_category", reason)
        # irreversible steps never fall back even for timeout
        decision.irreversible = True
        refused, reason = router.fallback(decision, "timeout")
        self.assertIsNone(refused)
        self.assertIn("irreversible_step", reason)

    def test_may_fallback_policy(self):
        self.assertTrue(may_fallback("timeout")[0])
        self.assertFalse(may_fallback("captcha")[0])
        self.assertFalse(may_fallback("timeout", irreversible=True)[0])

    def test_engine_registry_reports_statuses(self):
        reg = EngineRegistry(probes=_probes({"playwright_native": True, "playwright_cdp": False, "selenium": False, "agent_browser": False, "browser_skill": False}))
        rows = {r["name"]: r for r in reg.describe_all()}
        self.assertTrue(rows["playwright_native"]["available"])
        self.assertFalse(rows["selenium"]["available"])
        self.assertTrue(rows["human_review"]["available"])
        self.assertIn("capabilities", rows["playwright_native"])


if __name__ == "__main__":
    unittest.main()
