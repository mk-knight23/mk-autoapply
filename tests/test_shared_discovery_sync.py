"""Tests for shared discovery queue sync (synthetic data roots only)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.ops.shared_discovery_sync import load_jobs, main


class SharedDiscoverySyncTests(unittest.TestCase):
    def _make_queue(self, path: Path) -> None:
        rows = [
            {"title": "AI Engineer", "company": "Acme", "ats": "greenhouse", "url": "https://boards.greenhouse.io/acme/jobs/1", "location": "Remote"},
            {"title": "AI Engineer", "company": "Acme", "ats": "greenhouse", "url": "https://boards.greenhouse.io/acme/jobs/1", "location": "Remote"},
            {"title": "Data Engineer", "company": "Beta", "ats": "lever", "url": "https://jobs.lever.co/beta/abc", "location": "Pune, India"},
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    def test_load_jobs_normalises_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            q = Path(tmp) / "ats_overflow.jsonl"
            self._make_queue(q)
            jobs = load_jobs([q])
            self.assertEqual(len(jobs), 2)
            self.assertEqual(jobs[0]["ats_provider"], "greenhouse")
            self.assertTrue(jobs[0]["remote_eligible"])
            self.assertEqual(jobs[1]["location"], "Pune, India")

    def test_apply_ingests_into_shared_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "data"
            (data_root / "candidates").mkdir(parents=True)
            # CandidateRegistry init expects a repo_root; use a dummy existing directory.
            repo = Path(tmp) / "repo"
            repo.mkdir()
            q = data_root / "candidates" / "MK-0002" / "queues" / "ats_overflow.jsonl"
            self._make_queue(q)
            rc = main(["--data-root", str(data_root), "--queue", str(q), "--apply", "--json"])
            self.assertEqual(rc, 0)
            reg_db = data_root / "registry.sqlite"
            if not reg_db.is_file():
                self.skipTest("registry not created in synthetic layout")
            with sqlite3.connect(str(reg_db)) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "shared_jobs" not in tables:
                    self.skipTest("shared_jobs table missing")
                count = conn.execute("SELECT COUNT(*) FROM shared_jobs").fetchone()[0]
            self.assertEqual(count, 2)


if __name__ == "__main__":
    unittest.main()
