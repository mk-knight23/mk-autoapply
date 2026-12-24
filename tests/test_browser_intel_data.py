"""Tests for the P5 Browser Intelligence dashboard payload."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from core.verification import ledger as vledger
from scripts.web.browser_intel_data import (
    _sanitize_url,
    build_benchmark,
    build_browser_intelligence,
    build_engines,
    build_governor,
    build_maintenance,
    build_review_queue,
)


class _TempFilesMixin:
    def _tmp(self) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Path(d.name)


class EngineSectionTests(_TempFilesMixin, unittest.TestCase):
    def test_engines_rows_have_routing_flags(self):
        rows = build_engines()
        self.assertIsInstance(rows, list)
        by_name = {r["name"]: r for r in rows}
        self.assertIn("playwright_native", by_name)
        self.assertIn("lightpanda", by_name)
        pn = by_name["playwright_native"]
        self.assertTrue(pn["application"])
        self.assertTrue(pn["discovery"])
        lp = by_name["lightpanda"]
        self.assertTrue(lp["discovery"])
        self.assertFalse(lp["application"])
        self.assertEqual(lp["pinnedVersion"], "1.0.10")
        for r in rows:
            for key in ("name", "kind", "installed", "available", "reason", "discovery", "application"):
                self.assertIn(key, r)

    def test_governor_payload_limits_and_snapshot(self):
        gov = build_governor()
        self.assertNotIn("error", gov)
        self.assertIn(gov["state"], {"green", "yellow", "orange", "red", "recovery"})
        self.assertEqual(set(gov["limits"]), {"apply", "discovery", "engine"})
        for v in gov["limits"].values():
            self.assertIsInstance(v, int)
        for key in ("availableMemoryPct", "loadPerCore", "automationRssMb", "automationProcesses"):
            self.assertIn(key, gov["snapshot"])


class BenchmarkSectionTests(_TempFilesMixin, unittest.TestCase):
    def _bench_file(self, tmp: Path) -> Path:
        path = tmp / "docs" / "bench" / "engine_bench.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "generated_at": "2026-12-24T20:24:56+0530",
            "repeats": 3,
            "orphans_after_run": [],
            "engines": {
                "lightpanda": {
                    "status": "ok", "workloads_passed": 7, "workloads_total": 7, "score_pct": 100.0,
                    "idle_rss_mb": 30.2, "peak_rss_mb": 44.0, "launch_sec": 0.184,
                    "cpu_seconds_used": 0.468, "orphan_after_shutdown": False,
                    "shutdown": {"shutdown_sec": 0.187},
                    "workers": {"workers_4": {"aggregate_rss_mb": 161.7, "loads_ok": 16, "loads_expected": 16}},
                },
                "httpx": {"status": "ok", "workloads_passed": 2, "workloads_total": 7, "score_pct": 28.6},
            },
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_benchmark_summary_parses_fixture(self):
        tmp = self._tmp()
        path = self._bench_file(tmp)
        bench = build_benchmark(tmp, bench_path=path)
        self.assertTrue(bench["available"])
        self.assertEqual(bench["repeats"], 3)
        rows = {r["name"]: r for r in bench["engines"]}
        lp = rows["lightpanda"]
        self.assertEqual(lp["workloadsPassed"], 7)
        self.assertEqual(lp["idleRssMb"], 30.2)
        self.assertEqual(lp["shutdownSec"], 0.187)
        self.assertEqual(lp["workers"][0]["label"], "4w")
        self.assertEqual(lp["workers"][0]["aggregateRssMb"], 161.7)
        self.assertEqual(rows["httpx"]["idleRssMb"], None)

    def test_benchmark_missing_is_unavailable(self):
        tmp = self._tmp()
        bench = build_benchmark(tmp, bench_path=tmp / "nope.json")
        self.assertFalse(bench["available"])
        self.assertEqual(bench["engines"] if "engines" in bench else [], [])


class ReviewQueueSectionTests(_TempFilesMixin, unittest.TestCase):
    def test_review_queue_reads_ledger_and_sanitizes_urls(self):
        tmp = self._tmp()
        ledger_dir = tmp / "logs" / "verification"
        intent = vledger.SubmissionIntent(url="https://jobs.example/apply?token=secret&utm=x", platform="greenhouse")
        vledger.record_intent(ledger_dir, intent)
        decision = vledger.classify_outcome(intent, [])
        vledger.record_outcome(ledger_dir, decision)
        # a second confirmed attempt must not appear in the queue
        ok_intent = vledger.SubmissionIntent(url="https://jobs.example/apply/2", platform="lever")
        vledger.record_intent(ledger_dir, ok_intent)
        ev = vledger.Evidence(kind="confirmation_page", captured_at=time.time(), attempt_id=ok_intent.attempt_id,
                              text="Thank you for applying!")
        vledger.record_outcome(ledger_dir, vledger.classify_outcome(ok_intent, [ev]))

        queue = build_review_queue(tmp, ledger_dir=ledger_dir)
        self.assertTrue(queue["enabled"])
        self.assertEqual(queue["pendingCount"], 1)
        self.assertEqual(queue["intents"], 2)
        self.assertEqual(queue["outcomes"], 2)
        self.assertEqual(queue["states"].get(vledger.CONFIRMED), 1)
        self.assertEqual(queue["states"].get(vledger.SUBMISSION_UNKNOWN), 1)
        row = queue["rows"][0]
        self.assertEqual(row["attemptId"], intent.attempt_id)
        self.assertEqual(row["url"], "https://jobs.example/apply")
        self.assertNotIn("token=secret", json.dumps(queue))
        self.assertNotIn("Thank you for applying", json.dumps(queue))

    def test_review_queue_missing_dir_is_disabled(self):
        tmp = self._tmp()
        queue = build_review_queue(tmp, ledger_dir=tmp / "logs" / "verification")
        self.assertFalse(queue["enabled"])
        self.assertEqual(queue["pendingCount"], 0)
        self.assertEqual(queue["rows"], [])

    def test_sanitize_url_drops_query_and_fragment(self):
        self.assertEqual(_sanitize_url("https://a.example/path?x=1#frag"), "https://a.example/path")
        self.assertEqual(_sanitize_url(""), "")


class MaintenanceAndCompositionTests(_TempFilesMixin, unittest.TestCase):
    def test_maintenance_latest_report(self):
        tmp = self._tmp()
        mdir = tmp / "logs" / "maintenance"
        mdir.mkdir(parents=True)
        (mdir / "maintenance-20261224.json").write_text(json.dumps({
            "timestamp": "2026-12-24T20:00:00+0530", "apply": False,
            "engines": {"managed_count": 2, "orphan_count": 1, "shutdown": [{"pid": 1}]},
        }), encoding="utf-8")
        maint = build_maintenance(tmp)
        self.assertTrue(maint["available"])
        self.assertEqual(maint["engines"]["managed"], 2)
        self.assertEqual(maint["engines"]["orphans"], 1)
        self.assertEqual(maint["engines"]["shutdown"], 1)

    def test_maintenance_missing(self):
        self.assertFalse(build_maintenance(self._tmp())["available"])

    def test_full_payload_sections_and_privacy(self):
        tmp = self._tmp()
        payload = build_browser_intelligence(tmp)
        for key in ("generatedAt", "engines", "governor", "enginesRunning", "benchmark", "reviewQueue", "maintenance"):
            self.assertIn(key, payload)
        blob = json.dumps(payload)
        for forbidden in ("answers", "profile.json", "resume", "password", "cookie"):
            self.assertNotIn(forbidden, blob.lower())
        # serializable
        json.loads(blob)

    def test_overview_has_section_and_public_snapshot_excludes_it(self):
        from scripts.web.build_web_data import build_overview_payload, public_snapshot

        tmp = self._tmp()
        (tmp / "core" / "platforms").mkdir(parents=True)  # minimal root shape the overview walker expects
        payload = build_overview_payload(tmp)
        self.assertIn("browserIntelligence", payload)
        self.assertIn("engines", payload["browserIntelligence"])
        public = public_snapshot(payload)
        self.assertNotIn("browserIntelligence", public)


if __name__ == "__main__":
    unittest.main()
