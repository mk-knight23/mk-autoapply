"""Tests for portal_batch rate-limit cooldown recording and maintenance shared-sync."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from scripts.tools.portal_batch import indeed_cooldown_active, record_indeed_cooldown


class PortalCooldownTests(unittest.TestCase):
    def test_record_and_detect_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(indeed_cooldown_active(root))
            record_indeed_cooldown(root, minutes=10)
            self.assertTrue(indeed_cooldown_active(root))
            deadline = float((root / "logs" / "indeed_cooldown.txt").read_text().strip())
            self.assertGreater(deadline, time.time() + 500)
            self.assertLess(deadline, time.time() + 700)
            # expired cooldown is inactive
            (root / "logs" / "indeed_cooldown.txt").write_text(f"{time.time() - 5:.0f}\n")
            self.assertFalse(indeed_cooldown_active(root))


class MaintenanceSharedSyncTests(unittest.TestCase):
    def test_maintenance_tick_ingests_shared_jobs(self):
        from scripts.ops.maintenance_tick import run_maintenance

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "live"
            root.mkdir()
            data = Path(tmp) / "data"
            q = data / "candidates" / "MK-0003" / "queues" / "ats_overflow.jsonl"
            q.parent.mkdir(parents=True)
            q.write_text(json.dumps({
                "title": "Cloud Support Engineer",
                "company": "Acme",
                "ats": "greenhouse",
                "url": "https://boards.greenhouse.io/acme/jobs/1",
                "location": "Remote",
            }) + "\n", encoding="utf-8")
            import os
            from unittest import mock
            with mock.patch.dict(os.environ, {"HOME": tmp}):
                report = run_maintenance(root, apply=True, browser_cache=False, close_idle=False,
                                         shared_sync=True, data_roots=[str(data)])
            self.assertIn("shared_sync", report)
            self.assertEqual(report["shared_sync"]["ingest"]["ingested"], 1)
            self.assertTrue((root / "logs" / "maintenance").is_dir())


if __name__ == "__main__":
    unittest.main()
