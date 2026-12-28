"""Platform health report tests (scripts/ops/platform_health.py) — temp fixture, read-only."""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from scripts.ops import platform_health as ph

NOW = datetime(2026, 12, 28, 12, 0, 0)
NOW_TS = 1_800_000_000.0
FUTURE_UNTIL = NOW_TS + 7200.0
PAST_UNTIL = NOW_TS - 60.0

HEADER = "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"


def _row(platform: str, status: str, when: datetime, job_id: str = "1") -> str:
    return f"{when.isoformat(timespec='seconds')},{platform},{job_id},Engineer,Acme,https://x/{job_id},{status},,\n"


class PlatformHealthFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "logs" / "orchestrator").mkdir(parents=True)
        (self.root / "core" / "platforms").mkdir(parents=True)
        for name in ("ziprecruiter", "ats", "ats_secondary", "wellfound", "customplatform"):
            (self.root / "core" / "platforms" / name).mkdir()
        (self.root / "core" / "platforms" / "base.py").write_text("", encoding="utf-8")

        rows = [
            _row("ziprecruiter", "submitted", NOW - timedelta(days=1), "1"),
            _row("ziprecruiter", "failed", NOW - timedelta(days=2), "2"),
            _row("ziprecruiter", "skipped", NOW - timedelta(days=3), "3"),
            _row("ziprecruiter", "failed", NOW - timedelta(days=30), "4"),  # outside window
            _row("wellfound", "needs_review", NOW - timedelta(days=4), "5"),
            _row("wellfound", "submission_unknown", NOW - timedelta(days=5), "6"),
            _row("wellfound", "dry_run", NOW - timedelta(days=1), "7"),  # untracked status
            _row("indeed", "submitted", NOW - timedelta(hours=2), "8"),
            _row("naukrigulf", "submitted", NOW - timedelta(days=8), "9"),  # outside window
        ]
        (self.root / "applications.csv").write_text(HEADER + "".join(rows), encoding="utf-8")

        state = {
            "mode": "parallel",
            "updated_at": NOW_TS,
            "workers": {
                "ziprecruiter": {"id": "ziprecruiter", "platform": "ziprecruiter", "state": "running", "attempts": 5},
                "ats-greenhouse": {"id": "ats-greenhouse", "platform": "ats", "state": "completed", "attempts": 133},
                "ats-lever": {"id": "ats-lever", "platform": "ats", "state": "failed", "attempts": 2},
                "ghost": "not-a-dict",
            },
        }
        (self.root / "logs" / "orchestrator" / "state.json").write_text(json.dumps(state), encoding="utf-8")

        limits = {
            "version": 1,
            "platforms": {
                "wellfound": {
                    "kind": "account_cap",
                    "attempts": 2,
                    "until": FUTURE_UNTIL,
                    "updated_at": NOW_TS - 10,
                    "last_reason": "maximum number of active applications",
                },
                "dice": {"kind": "rate_limited", "attempts": 1, "until": PAST_UNTIL, "updated_at": NOW_TS - 100},
            },
        }
        (self.root / "logs" / "platform_limits.json").write_text(json.dumps(limits), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _report(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("now_ts", NOW_TS)
        return ph.build_report(self.root, **kw)

    def _row(self, report, platform):
        for r in report["platforms"]:
            if r["platform"] == platform:
                return r
        self.fail(f"platform {platform} missing from report")

    # ------------------------------------------------------------------ ledger

    def test_ledger_counts_and_window(self):
        rep = self._report()
        self.assertTrue(rep["ledger"]["available"])
        zr = self._row(rep, "ziprecruiter")["counts"]
        self.assertEqual(zr, {"submitted": 1, "failed": 1, "skipped": 1, "needs_review": 0, "submission_unknown": 0})
        wf = self._row(rep, "wellfound")["counts"]
        self.assertEqual(wf["needs_review"], 1)
        self.assertEqual(wf["submission_unknown"], 1)
        self.assertEqual(wf["submitted"], 0)
        # 8-day-old and 30-day-old rows are excluded from the 7-day window
        self.assertEqual(self._row(rep, "indeed")["counts"]["submitted"], 1)
        self.assertEqual(self._row(rep, "naukrigulf")["counts"]["submitted"], 0)
        self.assertEqual(rep["ledger"]["other_statuses"], {"dry_run": 1})

    # ------------------------------------------------------------------ drivers

    def test_driver_discovery(self):
        rep = self._report()
        zr = self._row(rep, "ziprecruiter")
        self.assertTrue(zr["driver_present"])
        self.assertEqual(zr["driver_dirs"], ["ziprecruiter"])
        ats = self._row(rep, "ats")
        self.assertTrue(ats["driver_present"])
        self.assertEqual(ats["driver_dirs"], ["ats", "ats_secondary"])
        self.assertFalse(self._row(rep, "linkedin")["driver_present"])
        self.assertEqual(self._row(rep, "linkedin")["driver_dirs"], [])
        self.assertIn("customplatform", rep["driver_scan"]["unmapped"])
        self.assertNotIn("base.py", rep["driver_scan"]["discovered"])

    # ------------------------------------------------------------------ cooldown

    def test_cooldown_active_expired_and_absent(self):
        rep = self._report()
        wf = self._row(rep, "wellfound")
        self.assertEqual(wf["cooldown_status"], "active")
        self.assertIsNotNone(wf["cooldown"])
        self.assertEqual(wf["cooldown"]["kind"], "account_cap")
        self.assertAlmostEqual(wf["cooldown"]["remaining"], 7200.0, places=3)
        self.assertTrue(wf["cooldown"]["until_iso"])
        dice = self._row(rep, "dice")
        self.assertEqual(dice["cooldown_status"], "clear")
        self.assertIsNone(dice["cooldown"])
        zr = self._row(rep, "ziprecruiter")
        self.assertEqual(zr["cooldown_status"], "clear")
        self.assertIsNone(zr["cooldown"])

    def test_cooldown_without_limits_file(self):
        (self.root / "logs" / "platform_limits.json").unlink()
        rep = self._report()
        self.assertFalse(rep["limits"]["file_exists"])
        for row in rep["platforms"]:
            self.assertEqual(row["cooldown_status"], "no-limits-file")
            self.assertIsNone(row["cooldown"])

    # ------------------------------------------------------------------ state

    def test_worker_state(self):
        rep = self._report()
        self.assertTrue(rep["orchestrator_state"]["available"])
        zr = self._row(rep, "ziprecruiter")
        self.assertEqual([w["id"] for w in zr["workers"]], ["ziprecruiter"])
        self.assertEqual(zr["workers"][0]["state"], "running")
        ats = self._row(rep, "ats")
        self.assertEqual({w["state"] for w in ats["workers"]}, {"completed", "failed"})
        self.assertEqual(self._row(rep, "linkedin")["workers"], [])

    # ------------------------------------------------------------------ tolerance

    def test_missing_files_never_raise(self):
        with tempfile.TemporaryDirectory() as empty:
            rep = ph.build_report(Path(empty), now=NOW, now_ts=NOW_TS)
            self.assertFalse(rep["ledger"]["available"])
            self.assertEqual(rep["ledger"]["error"], "missing")
            self.assertFalse(rep["limits"]["file_exists"])
            self.assertFalse(rep["orchestrator_state"]["available"])
            self.assertEqual(len(rep["platforms"]), len(ph.KNOWN_PLATFORMS))
            for row in rep["platforms"]:
                self.assertEqual(row["counts"]["submitted"], 0)
                self.assertIsNone(row["cooldown"])
                self.assertEqual(row["workers"], [])
            # still renderable and JSON-serialisable
            text = ph.render_table(rep)
            self.assertIn("unknown", text)
            json.dumps(rep)

    def test_corrupt_files_never_raise(self):
        (self.root / "logs" / "orchestrator" / "state.json").write_text("{not json", encoding="utf-8")
        (self.root / "logs" / "platform_limits.json").write_text("garbage{", encoding="utf-8")
        (self.root / "applications.csv").write_text("foo,bar\n1,2\n", encoding="utf-8")
        rep = self._report()
        self.assertFalse(rep["orchestrator_state"]["available"])
        self.assertFalse(rep["ledger"]["available"])
        self.assertIn("missing required columns", rep["ledger"]["error"])
        # limits file exists but is junk -> treated as clear, not a crash
        self.assertTrue(rep["limits"]["file_exists"])
        self.assertEqual(self._row(rep, "wellfound")["cooldown_status"], "clear")
        self.assertIsNone(self._row(rep, "wellfound")["cooldown"])
        ph.render_table(rep)
        json.dumps(rep)

    # ------------------------------------------------------------------ CLI / JSON shape

    def test_cli_json_shape(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ph.main(["--root", str(self.root), "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        for key in (
            "root",
            "generated_at",
            "read_only",
            "window_days",
            "ledger",
            "limits",
            "orchestrator_state",
            "driver_scan",
            "platforms",
        ):
            self.assertIn(key, payload)
        self.assertTrue(payload["read_only"])
        self.assertEqual(len(payload["platforms"]), len(ph.KNOWN_PLATFORMS))
        names = [r["platform"] for r in payload["platforms"]]
        self.assertEqual(sorted(names), sorted(ph.KNOWN_PLATFORMS))
        for row in payload["platforms"]:
            for key in (
                "platform",
                "driver_present",
                "driver_dirs",
                "counts",
                "cooldown",
                "cooldown_status",
                "workers",
            ):
                self.assertIn(key, row)
            self.assertEqual(set(row["counts"]), set(ph.TRACKED_STATUSES))
        self.assertNotIn("candidates", payload)

    def test_cli_table_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ph.main(["--root", str(self.root)])
        self.assertEqual(code, 0)
        text = buf.getvalue()
        self.assertIn("PLATFORM", text)
        for name in ph.KNOWN_PLATFORMS:
            self.assertIn(name, text)
        self.assertIn("MISSING", text)  # linkedin/glassdoor drivers absent in fixture
        self.assertIn("account_cap", text)

    # ------------------------------------------------------------------ candidates

    def test_candidates_registry_available(self):
        db = self.root / "data" / "registry.sqlite"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE candidates (candidate_id TEXT PRIMARY KEY, full_name TEXT, status TEXT,"
            " live_apply_allowed INTEGER, daily_limit INTEGER, archived_at TEXT)"
        )
        conn.execute("INSERT INTO candidates VALUES ('MK-0001','Owner','active',1,25,NULL)")
        conn.execute("INSERT INTO candidates VALUES ('MK-0002','Other','paused',0,10,NULL)")
        conn.commit()
        conn.close()
        rep = self._report(include_candidates=True)
        self.assertEqual(rep["candidates"]["status"], "ok")
        ids = [c["candidate_id"] for c in rep["candidates"]["candidates"]]
        self.assertEqual(ids, ["MK-0001", "MK-0002"])
        self.assertTrue(rep["candidates"]["candidates"][0]["live_apply_allowed"])

    def test_candidates_registry_unavailable(self):
        with tempfile.TemporaryDirectory() as other:
            root = Path(other)
            with mock.patch.dict("os.environ", {"MK_DATA_DIR": ""}, clear=False):
                rep = ph.build_report(root, now=NOW, now_ts=NOW_TS, include_candidates=True)
            self.assertEqual(rep["candidates"]["status"], "registry unavailable")
            self.assertEqual(rep["candidates"]["candidates"], [])
            buf = io.StringIO()
            with redirect_stdout(buf):
                ph.main(["--root", str(root), "--candidates"])
            self.assertIn("registry unavailable", buf.getvalue())

    # ------------------------------------------------------------------ read-only

    def test_never_writes_into_root(self):
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}
        buf = io.StringIO()
        with redirect_stdout(buf):
            ph.main(["--root", str(self.root), "--json", "--candidates"])
        after = {p: p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
