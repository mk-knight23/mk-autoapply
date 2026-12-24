"""Tests for safe data-root candidate consolidation (synthetic temp roots only)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.ops.migrate_roots import (
    apply_migration,
    plan_migration,
    rollback_migration,
    verify_migration,
)


def _make_registry(path: Path, candidate_id: str, name: str, ws: str, status: str = "paused") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS candidates (
                candidate_id TEXT PRIMARY KEY, full_name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active', authorization_status TEXT NOT NULL DEFAULT 'pending',
                live_apply_allowed INTEGER NOT NULL DEFAULT 0, is_owner INTEGER NOT NULL DEFAULT 0,
                cdp_port INTEGER NOT NULL DEFAULT 9222, target_roles_json TEXT NOT NULL DEFAULT '[]',
                daily_limit INTEGER NOT NULL DEFAULT 25, workspace_path TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT DEFAULT NULL
            );
            CREATE TABLE IF NOT EXISTS candidate_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT NOT NULL, event_type TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS candidate_schedules (
                candidate_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
                allowed_platforms_json TEXT NOT NULL DEFAULT '["ats"]', working_days_json TEXT NOT NULL DEFAULT '["mon"]',
                start_hour INTEGER NOT NULL DEFAULT 9, end_hour INTEGER NOT NULL DEFAULT 18,
                timezone TEXT NOT NULL DEFAULT 'UTC', daily_limit INTEGER NOT NULL DEFAULT 25,
                weekly_limit INTEGER NOT NULL DEFAULT 100, mode TEXT NOT NULL DEFAULT 'dry_run',
                last_run_at TEXT DEFAULT NULL, last_result_json TEXT DEFAULT '{}', updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT OR REPLACE INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
            (candidate_id, name, "x@example.com", status, "approved", 1, 0, 9223, '["Data Engineer"]', 25, ws,
             "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        conn.execute("INSERT INTO candidate_events (candidate_id,event_type,detail_json,created_at) VALUES (?,?,?,?)",
                     (candidate_id, "created", "{}", "2026-01-01T00:00:00+00:00"))
        conn.commit()


class MigrateRootsTests(unittest.TestCase):
    def test_plan_apply_verify_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src_root = base / ".mk-autoapply-data"
            dst_root = base / "mk-autoapply-data"
            cid = "MK-0002"
            ws = src_root / "candidates" / cid
            (ws / "resumes").mkdir(parents=True)
            (ws / "resumes" / "r.pdf").write_bytes(b"%PDF-fake")
            (ws / "profile.json").write_text(json.dumps({
                "fullName": "Test Candidate",
                "resumePath": str(ws / "resumes" / "r.pdf"),
                "resumesDir": str(ws / "resumes"),
            }), encoding="utf-8")
            (ws / "STOP").write_text("paused", encoding="utf-8")
            _make_registry(src_root / "registry.sqlite", cid, "Test Candidate", str(ws), "paused")
            # Existing target root with another candidate
            _make_registry(dst_root / "registry.sqlite", "MK-0003", "Other", str(dst_root / "candidates" / "MK-0003"))

            plan = plan_migration(src_root, dst_root, cid)
            self.assertTrue(plan["ok"], plan)
            self.assertEqual(plan["blockers"], [])

            # Chrome running on source profile blocks apply
            blocked = plan_migration(src_root, dst_root, cid, ps_output=f" 1 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={ws.resolve()}/browser_data/chrome")
            self.assertFalse(blocked["ok"])
            self.assertTrue(any("chrome_running" in b for b in blocked["blockers"]))

            applied = apply_migration(src_root, dst_root, cid, ps_output="")
            self.assertTrue(applied["applied"], applied)
            manifest = Path(applied["manifest"]["manifest_path"])
            self.assertTrue(manifest.is_file())
            # source untouched
            self.assertTrue(ws.is_dir())
            self.assertTrue((ws / "STOP").is_file())
            # target copied + paths rewritten + STOP preserved
            dst_ws = dst_root / "candidates" / cid
            self.assertTrue((dst_ws / "STOP").is_file())
            prof = json.loads((dst_ws / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(Path(prof["resumePath"]).resolve(), (dst_ws / "resumes" / "r.pdf").resolve())
            self.assertNotIn(str(src_root), json.dumps(prof))
            # both candidates visible in target registry
            with sqlite3.connect(str(dst_root / "registry.sqlite")) as conn:
                ids = {r[0] for r in conn.execute("SELECT candidate_id FROM candidates")}
                n_events = conn.execute("SELECT COUNT(*) FROM candidate_events WHERE candidate_id=?", (cid,)).fetchone()[0]
            self.assertEqual(ids, {"MK-0002", "MK-0003"})
            self.assertEqual(n_events, 1)
            verify = verify_migration(manifest)
            self.assertTrue(verify["ok"], verify)

            # idempotent second apply
            again = apply_migration(src_root, dst_root, cid, ps_output="")
            self.assertTrue(again.get("already_migrated"))

            # rollback removes target copy/row only; source remains
            rb = rollback_migration(manifest)
            self.assertTrue(rb["ok"], rb)
            self.assertFalse(dst_ws.exists())
            self.assertTrue(ws.is_dir())
            with sqlite3.connect(str(dst_root / "registry.sqlite")) as conn:
                ids = {r[0] for r in conn.execute("SELECT candidate_id FROM candidates")}
            self.assertEqual(ids, {"MK-0003"})

    def test_missing_source_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = plan_migration(Path(tmp) / "src", Path(tmp) / "dst", "MK-9999")
            self.assertFalse(plan["ok"])
            self.assertIn("source_workspace_missing", plan["blockers"])


if __name__ == "__main__":
    unittest.main()
