"""Tests for the cross-platform rate-limit / cooldown guard."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from core.common import rate_limits as rl
from core.common.logger import log_application


class RateLimitClassificationTest(unittest.TestCase):
    def test_classify_account_cap(self):
        self.assertEqual(
            rl.classify_limit_reason(
                "GraphQL errors during CreateJobApplication: Sorry, you've reached the "
                "maximum number of active applications."
            ),
            "account_cap",
        )
        # driver's own cap reason string (underscored)
        self.assertEqual(
            rl.classify_limit_reason("wellfound_active_application_cap: GraphQL errors"),
            "account_cap",
        )

    def test_classify_rate_limited(self):
        for text in (
            "failed: HTTP 429 Too Many Requests",
            "rate_limited",
            "You have been rate limited by Indeed",
            "too many requests page",
            "429 too many",
        ):
            self.assertEqual(rl.classify_limit_reason(text), "rate_limited", text)

    def test_classify_security_challenge(self):
        self.assertEqual(
            rl.classify_limit_reason("GraphQL HTTP 403 security check loading..."),
            "security_challenge",
        )
        self.assertEqual(rl.classify_limit_reason("Cloudflare Just a moment..."), "security_challenge")

    def test_classify_captcha(self):
        self.assertEqual(rl.classify_limit_reason("captcha_after_submit"), "captcha")

    def test_classify_none_for_normal_reasons(self):
        for text in ("", None, "company_already_applied", "required_field_empty: Address*",
                     "no_submit_button", "Page.goto timeout"):
            self.assertIsNone(rl.classify_limit_reason(text), text)

    def test_backoff_delay_bounded(self):
        for attempt in range(0, 20):
            d = rl.backoff_delay(attempt, base=2.0, cap=60.0)
            self.assertGreaterEqual(d, 60.0 * 0.7 - 1e-6 if attempt >= 6 else 0.0)
            self.assertLessEqual(d, 60.0 + 1e-6)


class RateLimitCooldownTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "limits.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_and_active(self):
        now = 1_000_000.0
        entry = rl.record_limit("wellfound", "account_cap", path=self.path, now=now)
        self.assertEqual(entry["attempts"], 1)
        self.assertEqual(entry["until"], now + 6 * 3600)
        info = rl.active_cooldown("wellfound", path=self.path, now=now + 10)
        self.assertIsNotNone(info)
        self.assertEqual(info["kind"], "account_cap")
        self.assertAlmostEqual(info["remaining"], 6 * 3600 - 10)

    def test_burst_suppression_does_not_escalate(self):
        now = 1_000_000.0
        rl.record_limit("wellfound", "account_cap", path=self.path, now=now)
        rl.record_limit("wellfound", "account_cap", path=self.path, now=now + 5)
        rl.record_limit("wellfound", "account_cap", path=self.path, now=now + 20)
        info = rl.active_cooldown("wellfound", path=self.path, now=now + 21)
        self.assertEqual(info["attempts"], 1)

    def test_escalates_after_burst_window_and_caps(self):
        now = 1_000_000.0
        rl.record_limit("ziprecruiter", "rate_limited", path=self.path, now=now)
        rl.record_limit("ziprecruiter", "rate_limited", path=self.path, now=now + 120)
        info = rl.active_cooldown("ziprecruiter", path=self.path, now=now + 121)
        self.assertEqual(info["attempts"], 2)
        # second attempt doubles the base (10m -> 20m), capped at 6h
        self.assertAlmostEqual(info["until"] - (now + 120), 20 * 60, places=3)
        prev = now + 120
        for i in range(12):
            nxt = prev + 7200
            rl.record_limit("ziprecruiter", "rate_limited", path=self.path, now=nxt)
            prev = nxt
        info = rl.active_cooldown("ziprecruiter", path=self.path, now=prev)
        self.assertLessEqual(info["until"] - prev, 6 * 3600 + 1e-6)

    def test_expired_cooldown_returns_none(self):
        now = 1_000_000.0
        rl.record_limit("indeed", "rate_limited", path=self.path, now=now)
        self.assertIsNone(rl.active_cooldown("indeed", path=self.path, now=now + 601))

    def test_submitted_clears_cooldown(self):
        now = 1_000_000.0
        rl.observe_result("mygreenhouse", "failed", "429 Too Many Requests", path=self.path, now=now)
        self.assertIsNotNone(rl.active_cooldown("mygreenhouse", path=self.path, now=now + 1))
        rl.observe_result("mygreenhouse", "submitted", "", path=self.path, now=now + 2)
        self.assertIsNone(rl.active_cooldown("mygreenhouse", path=self.path, now=now + 3))

    def test_captcha_needs_threshold(self):
        now = 1_000_000.0
        for i in range(2):
            self.assertIsNone(
                rl.observe_result("ats", "skipped", "captcha_after_submit", path=self.path, now=now + i * 5)
            )
            self.assertIsNone(rl.active_cooldown("ats", path=self.path, now=now + i * 5 + 1))
        rl.observe_result("ats", "skipped", "captcha_after_submit", path=self.path, now=now + 20)
        self.assertIsNotNone(rl.active_cooldown("ats", path=self.path, now=now + 21))

    def test_filter_platforms(self):
        now = time.time()
        rl.record_limit("wellfound", "account_cap", path=self.path, now=now)
        allowed, blocked = rl.filter_platforms(["wellfound", "ziprecruiter"], path=self.path, now=now)
        self.assertEqual(allowed, ["ziprecruiter"])
        self.assertIn("wellfound", blocked)

    def test_health_line(self):
        now = 1_000_000.0
        rl.record_limit("wellfound", "account_cap", path=self.path, now=now)
        info = rl.active_cooldown("wellfound", path=self.path, now=now)
        line = rl.health_line("wellfound", info)
        self.assertIn("account_cap", line)
        self.assertIn("remaining", line)

    def test_env_state_path(self):
        old = os.environ.get(rl.ENV_STATE_PATH)
        os.environ[rl.ENV_STATE_PATH] = str(self.path)
        try:
            rl.observe_result("ats", "failed", "HTTP 429 Too Many Requests", now=1000.0)
            self.assertTrue(self.path.exists())
            self.assertIsNotNone(rl.active_cooldown("ats", now=1001.0))
        finally:
            if old is None:
                os.environ.pop(rl.ENV_STATE_PATH, None)
            else:
                os.environ[rl.ENV_STATE_PATH] = old


class LedgerHookTest(unittest.TestCase):
    def test_log_application_records_wellfound_cap(self):
        old = os.environ.get(rl.ENV_STATE_PATH)
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[rl.ENV_STATE_PATH] = str(Path(tmp) / "limits.json")
            try:
                csv_path = str(Path(tmp) / "applications.csv")
                log_application(
                    platform="wellfound",
                    job_id="123",
                    title="AI Engineer",
                    company="Acme",
                    url="https://wellfound.com/jobs/123",
                    status="failed",
                    reason="GraphQL errors during CreateJobApplication: Sorry, you've reached "
                           "the maximum number of active applications.",
                    csv_path=csv_path,
                )
                scoped = Path(tmp) / "logs" / "platform_limits.json"
                self.assertIsNone(rl.active_cooldown("wellfound"), "workspace cap leaked into global cooldowns")
                info = rl.active_cooldown("wellfound", path=scoped)
                self.assertIsNotNone(info)
                self.assertEqual(info["kind"], "account_cap")
                # a normal skip must not create a cooldown for another platform
                log_application(
                    platform="ats", job_id="9", title="x", company="y",
                    url="https://job-boards.greenhouse.io/a/jobs/9",
                    status="skipped", reason="required_field_empty: Address*",
                    csv_path=csv_path,
                )
                self.assertIsNone(rl.active_cooldown("ats", path=scoped))
            finally:
                if old is None:
                    os.environ.pop(rl.ENV_STATE_PATH, None)
                else:
                    os.environ[rl.ENV_STATE_PATH] = old


if __name__ == "__main__":
    unittest.main()
