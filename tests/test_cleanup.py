"""Unit tests for scripts.ops.cleanup runtime hygiene utility."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.ops.cleanup import run_cleanup  # noqa: E402


class TestCleanup(unittest.TestCase):
    def test_dry_run_and_apply_preserves_active_state_and_recent_claims(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Protected files & directories
            (root / "applications.csv").write_text("h\n1\n", encoding="utf-8")
            (root / "profile.json").write_text("{}", encoding="utf-8")
            (root / "STOP").write_text("", encoding="utf-8")
            ev = root / "logs" / "evidence"
            ev.mkdir(parents=True)
            (ev / "proof.png").write_bytes(b"png")

            # Cleanable targets
            (root / "backups").mkdir()
            (root / ".mypy_cache").mkdir()
            (root / ".mypy_cache" / "x.json").write_text("{}", encoding="utf-8")
            (root / "core" / "__pycache__").mkdir(parents=True)
            (root / "core" / "__pycache__" / "a.pyc").write_bytes(b"x")
            (root / ".DS_Store").write_bytes(b"ds")

            claims = root / "logs" / "company_claims"
            claims.mkdir(parents=True)
            fresh_claim = claims / "acme.claim"
            stale_claim = claims / "oldco.claim"
            fresh_claim.write_text("acme", encoding="utf-8")
            stale_claim.write_text("oldco", encoding="utf-8")
            now = 2_000_000.0
            os.utime(fresh_claim, (now - 60, now - 60))
            os.utime(stale_claim, (now - 3600, now - 3600))

            runs = root / "logs" / "runs"
            runs.mkdir(parents=True)
            for idx in range(4):
                rf = runs / f"sup-{idx}.log"
                rf.write_text("log\n", encoding="utf-8")
                age = 100 if idx < 2 else 200_000
                os.utime(rf, (now - age, now - age))

            (root / "logs" / "runner-20261217.log").write_text("old\n", encoding="utf-8")
            (root / "logs" / "runner-20261218.log").write_text("today\n", encoding="utf-8")
            dump = root / "logs" / "zr_modal_dump.json"
            dump.write_text("\n".join(f'{{"i": {i}}}' for i in range(600)) + "\n", encoding="utf-8")

            dry = run_cleanup(
                root, apply=False, keep_runs=2, keep_days=1,
                trim_dump_mb=0.001, trim_dump_lines=50, now_ts=now, today=date(2026, 12, 18),
            )
            self.assertFalse(dry["applied"])
            self.assertEqual(dry["expired_claims"], 1)
            self.assertEqual(dry["old_runs"], 2)
            self.assertTrue((root / "backups").exists())
            self.assertTrue(stale_claim.exists())

            applied = run_cleanup(
                root, apply=True, keep_runs=2, keep_days=1,
                trim_dump_mb=0.001, trim_dump_lines=50, now_ts=now, today=date(2026, 12, 18),
            )
            self.assertTrue(applied["applied"])
            self.assertFalse((root / "backups").exists())
            self.assertFalse((root / ".mypy_cache").exists())
            self.assertFalse((root / "core" / "__pycache__").exists())
            self.assertFalse((root / ".DS_Store").exists())
            self.assertFalse(stale_claim.exists())
            self.assertTrue(fresh_claim.exists())
            self.assertFalse((root / "logs" / "runner-20261217.log").exists())
            self.assertTrue((root / "logs" / "runner-20261218.log").exists())
            self.assertEqual(len(dump.read_text(encoding="utf-8").splitlines()), 50)
            self.assertTrue((root / "applications.csv").exists())
            self.assertTrue((root / "profile.json").exists())
            self.assertTrue((root / "STOP").exists())
            self.assertTrue((ev / "proof.png").exists())


if __name__ == "__main__":
    unittest.main()
