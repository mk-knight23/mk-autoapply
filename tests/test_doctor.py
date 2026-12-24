"""Tests for read-only diagnostics (mk doctor) and connector registry."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

from core.diagnostics.connectors import connector_rows, connector_summary
from core.diagnostics.doctor import CheckResult, redact, run_checks, run_doctor

ROOT = Path(__file__).resolve().parents[1]


class DoctorTests(unittest.TestCase):
    def test_timeout_and_failure_isolation(self):
        def slow():
            time.sleep(0.5)
            return CheckResult("slow", "ok", "done")

        def broken():
            raise RuntimeError("kaboom")

        def good():
            return CheckResult("good", "ok", "fine", data={"nested": {"token": "secret", "email": "a@b.com"}})

        results = run_checks({"slow": slow, "broken": broken, "good": good}, timeout_sec=0.1)
        by_name = {r.name: r for r in results}
        self.assertEqual(by_name["slow"].status, "fail")
        self.assertIn("timeout", by_name["slow"].detail)
        self.assertEqual(by_name["broken"].status, "fail")
        self.assertIn("RuntimeError", by_name["broken"].detail)
        self.assertEqual(by_name["good"].status, "ok")
        # redaction applied to nested data
        self.assertEqual(by_name["good"].data["nested"]["token"], "[redacted]")
        self.assertEqual(by_name["good"].data["nested"]["email"], "[redacted]")

    def test_only_filter(self):
        results = run_checks({"a": lambda: CheckResult("a", "ok"), "b": lambda: CheckResult("b", "ok")}, only=["b"])
        self.assertEqual([r.name for r in results], ["b"])

    def test_redact_helper(self):
        payload = {"password": "x", "nested": [{"api_key": "y"}, "mail me at user@example.com"], "ok": "value"}
        out = redact(payload)
        self.assertEqual(out["password"], "[redacted]")
        self.assertEqual(out["nested"][0]["api_key"], "[redacted]")
        self.assertEqual(out["nested"][1], "mail me at [redacted-email]")
        self.assertEqual(out["ok"], "value")

    def test_run_doctor_subset_is_read_only_json(self):
        report = run_doctor(only=["version", "python", "dependencies"], timeout_sec=5.0)
        self.assertTrue(report["read_only"])
        self.assertEqual(len(report["checks"]), 3)
        statuses = {c["name"]: c["status"] for c in report["checks"]}
        self.assertEqual(statuses["version"], "ok")
        self.assertEqual(statuses["python"], "ok")
        self.assertEqual(statuses["dependencies"], "ok")
        data = {c["name"]: c["data"] for c in report["checks"]}
        self.assertIn("playwright", data["dependencies"]["versions"])

    def test_doctor_cli_json(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/ops/mk_doctor.py"), "--json", "--check", "version"],
            capture_output=True, text=True, timeout=30, cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["read_only"])
        self.assertEqual(payload["checks"][0]["name"], "version")

    def test_connector_rows_are_read_only_metadata(self):
        rows = connector_rows()
        self.assertGreater(len(rows), 5)
        for row in rows:
            self.assertIn("name", row)
            self.assertIn("health", row)
            self.assertIn("operations", row)
            self.assertNotIn("password", json.dumps(row).lower())
        summary = connector_summary(rows)
        self.assertEqual(summary["total"], len(rows))
        self.assertIn("by_health", summary)


if __name__ == "__main__":
    unittest.main()
