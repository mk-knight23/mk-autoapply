"""Tests for scripts/ops/candidates_report.py (multi-root, read-only candidate report)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.candidates import storage
from core.candidates.storage import CandidateRegistry

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "candidates_report.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("candidates_report_under_test", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cr = _load_module()


class CandidatesReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = (self.tmp / "repo").resolve()
        self.repo.mkdir()
        self.canonical = (self.tmp / "canonical-data").resolve()
        self.tmp_home = (self.tmp / "home").resolve()
        self.legacy = self.tmp_home / ".mk-autoapply-data"
        (self.legacy / "candidates").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed(self, data_dir: Path, name: str, cid: str | None = None, **kwargs):
        reg = CandidateRegistry(data_dir=data_dir, repo_root=self.repo)
        rec = reg.create_candidate(full_name=name, candidate_id=cid, **kwargs)
        return reg, rec

    def _build_report(self):
        with mock.patch.dict(os.environ, {"MK_DATA_DIR": str(self.canonical)}), mock.patch.object(
            storage.Path, "home", return_value=self.tmp_home
        ):
            roots = storage.candidate_data_roots(self.repo)
            report = cr.build_report(self.repo)
        return roots, report

    def test_lists_candidates_from_canonical_and_legacy_roots(self) -> None:
        reg_c, owner = self._seed(self.canonical, "Owner Person", is_owner=True)
        reg_c.upsert_schedule(owner["candidate_id"], enabled=True, daily_limit=7, weekly_limit=30, mode="live")
        self._seed(self.canonical, "Second Canon", cid="MK-0002", daily_limit=5)
        reg_c.create_candidate(full_name="Decoy Canon", candidate_id="MK-0003")  # not in legacy
        reg_l, legacy_rec = self._seed(self.legacy, "Legacy Person", cid="MK-0003", daily_limit=9)
        reg_l.update_candidate(legacy_rec["candidate_id"], status="paused")

        roots, report = self._build_report()
        self.assertEqual([Path(r) for r in roots], [self.canonical, self.legacy])
        self.assertEqual(len(report), 2)
        self.assertEqual([Path(e["root"]) for e in report], [self.canonical, self.legacy])
        self.assertTrue(all(e["status"] == "ok" for e in report))

        canon_ids = [c["candidate_id"] for c in report[0]["candidates"]]
        self.assertEqual(canon_ids, ["MK-0001", "MK-0002", "MK-0003"])
        legacy_ids = [c["candidate_id"] for c in report[1]["candidates"]]
        self.assertEqual(legacy_ids, ["MK-0003"])

        c1 = report[0]["candidates"][0]
        self.assertEqual(c1["full_name"], "Owner Person")
        self.assertEqual(c1["cdp_port"], 9222)
        self.assertTrue(c1["is_owner"])
        self.assertTrue(c1["live_apply_allowed"])
        self.assertFalse(c1["paused"])
        self.assertEqual(c1["schedule"]["enabled"], True)
        self.assertEqual(c1["schedule"]["daily_limit"], 7)
        self.assertEqual(c1["schedule"]["weekly_limit"], 30)
        self.assertEqual(c1["schedule"]["mode"], "live")
        self.assertTrue(c1["last_event_at"])

        c2 = report[0]["candidates"][1]
        self.assertEqual(c2["daily_limit"], 5)
        self.assertIsNone(c2["schedule"])
        self.assertEqual(c2["cdp_port"], 9223)

        lc = report[1]["candidates"][0]
        self.assertEqual(lc["full_name"], "Legacy Person")
        self.assertTrue(lc["paused"])
        self.assertEqual(lc["status"], "paused")
        self.assertEqual(lc["daily_limit"], 9)
        self.assertEqual(Path(lc["root"]), self.legacy)
        self.assertTrue(lc["last_event_at"])

    def test_missing_root_and_corrupt_db_degrade_gracefully(self) -> None:
        # Canonical registry is corrupt; legacy has no registry at all.
        self.canonical.mkdir(parents=True, exist_ok=True)
        (self.canonical / "registry.sqlite").write_bytes(b"this is not sqlite" * 64)

        roots, report = self._build_report()
        self.assertEqual(len(report), 2)
        self.assertEqual(report[0]["root"], str(self.canonical))
        self.assertNotEqual(report[0]["status"], "ok")
        self.assertTrue(report[0]["error"])
        self.assertEqual(report[0]["candidates"], [])
        self.assertEqual(report[1]["root"], str(self.legacy))
        self.assertEqual(report[1]["status"], "missing")
        self.assertEqual(report[1]["candidates"], [])

    def test_missing_tables_report_unknown(self) -> None:
        self.canonical.mkdir(parents=True, exist_ok=True)
        db = self.canonical / "registry.sqlite"
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE candidates (candidate_id TEXT PRIMARY KEY, full_name TEXT, status TEXT,"
            " cdp_port INTEGER, daily_limit INTEGER, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "INSERT INTO candidates VALUES ('MK-0001', 'Bare Row', 'active', 9222, 25, 't', 't')"
        )
        conn.commit()
        conn.close()

        _, report = self._build_report()
        entry = report[0]
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(len(entry["candidates"]), 1)
        c = entry["candidates"][0]
        self.assertEqual(c["full_name"], "Bare Row")
        self.assertEqual(c["schedule"], cr.UNKNOWN)
        self.assertEqual(c["last_event_at"], cr.UNKNOWN)
        self.assertEqual(c["email"], cr.UNKNOWN)
        self.assertEqual(c["live_apply_allowed"], cr.UNKNOWN)

    def test_cli_json_parses_and_table_renders(self) -> None:
        self._seed(self.canonical, "Owner Person", is_owner=True)
        self._seed(self.legacy, "Legacy Person", cid="MK-0002")

        with mock.patch.dict(os.environ, {"MK_DATA_DIR": str(self.canonical)}), mock.patch.object(
            storage.Path, "home", return_value=self.tmp_home
        ):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cr.main(["--root", str(self.repo), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertIsInstance(payload, list)
            self.assertEqual(len(payload), 2)
            for entry in payload:
                self.assertIn("root", entry)
                self.assertIn("candidates", entry)
                self.assertIsInstance(entry["candidates"], list)
            self.assertEqual(payload[0]["candidates"][0]["candidate_id"], "MK-0001")
            self.assertEqual(payload[1]["candidates"][0]["candidate_id"], "MK-0002")

            table = io.StringIO()
            with contextlib.redirect_stdout(table):
                rc = cr.main(["--root", str(self.repo)])
            self.assertEqual(rc, 0)
            text = table.getvalue()
            self.assertIn("Owner Person", text)
            self.assertIn("Legacy Person", text)
            self.assertIn("cdp_port=", text)
            self.assertIn("read-only", text)

    def test_wal_snapshot_reads_uncheckpointed_rows(self) -> None:
        self.canonical.mkdir(parents=True, exist_ok=True)
        db = self.canonical / "registry.sqlite"
        conn = sqlite3.connect(str(db))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE candidates (candidate_id TEXT PRIMARY KEY, full_name TEXT, status TEXT,"
            " cdp_port INTEGER, live_apply_allowed INTEGER, created_at TEXT)"
        )
        conn.execute("CREATE TABLE candidate_events (id INTEGER PRIMARY KEY, candidate_id TEXT, created_at TEXT)")
        conn.execute("INSERT INTO candidates VALUES ('MK-0001', 'Wal Person', 'active', 9222, 1, 't')")
        conn.execute("INSERT INTO candidate_events (candidate_id, created_at) VALUES ('MK-0001', '2026-01-01T00:00:00+00:00')")
        conn.commit()
        try:
            wal = self.canonical / "registry.sqlite-wal"
            self.assertGreater(wal.stat().st_size, 0)
            _, report = self._build_report()
        finally:
            conn.close()
        entry = report[0]
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["candidates"][0]["full_name"], "Wal Person")
        self.assertEqual(entry["candidates"][0]["last_event_at"], "2026-01-01T00:00:00+00:00")

    def test_no_writes_to_live_roots(self) -> None:
        self._seed(self.canonical, "Owner Person", is_owner=True)
        self.canonical_db = self.canonical / "registry.sqlite"
        before = sorted(p.name for p in self.canonical.iterdir())
        size_before = self.canonical_db.stat().st_size
        self._build_report()
        after = sorted(p.name for p in self.canonical.iterdir())
        self.assertEqual(before, after)
        self.assertEqual(size_before, self.canonical_db.stat().st_size)


if __name__ == "__main__":
    unittest.main()
