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


    def test_browser_cache_pruning_skips_active_profiles_and_protects_auth_files(self) -> None:
        import tempfile
        from pathlib import Path
        from scripts.ops.cleanup import run_cleanup, active_browser_profiles, prune_browser_caches

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "live"
            root.mkdir()
            cand_root = Path(tmp) / "data"
            prof = cand_root / "candidates" / "MK-0002" / "browser_data" / "chrome"
            for rel in ("Default/Cache", "Default/Code Cache", "Default/Local Storage", "Default/IndexedDB", "Default/Service Worker"):
                d = prof / rel
                d.mkdir(parents=True)
                (d / "f").write_bytes(b"x" * 100)
            (prof / "Default" / "Cookies").write_text("cookie", encoding="utf-8")
            old_bak = root / "answers.json.bak-20260101"
            old_bak.write_text("{}", encoding="utf-8")
            old_ts = 2_000_000.0
            os.utime(old_bak, (old_ts - 30 * 86400, old_ts - 30 * 86400))

            ps = f"  123 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={prof} --remote-debugging-port=9223\n"
            self.assertIn(str(prof.resolve()), active_browser_profiles(ps))

            # While active: nothing pruned
            dry_active = run_cleanup(
                root, apply=True, data_roots=[cand_root], browser_cache=True,
                active_profiles=active_browser_profiles(ps), now_ts=old_ts,
            )
            self.assertEqual(dry_active["browser_cache_dirs"], 0)
            self.assertEqual(dry_active["browser_profiles_skipped_active"], 1)
            self.assertTrue((prof / "Default" / "Cache").exists())
            self.assertFalse(old_bak.exists())  # old backup still cleaned independently

            # Closed profile: only allow-listed cache dirs removed, auth state preserved
            dry_closed = run_cleanup(
                root, apply=True, data_roots=[cand_root], browser_cache=True,
                active_profiles=set(), now_ts=old_ts,
            )
            self.assertEqual(dry_closed["browser_cache_dirs"], 2)
            self.assertGreater(dry_closed["browser_cache_bytes"], 0)
            self.assertFalse((prof / "Default" / "Cache").exists())
            self.assertFalse((prof / "Default" / "Code Cache").exists())
            self.assertTrue((prof / "Default" / "Local Storage").exists())
            self.assertTrue((prof / "Default" / "IndexedDB").exists())
            self.assertTrue((prof / "Default" / "Service Worker").exists())
            self.assertTrue((prof / "Default" / "Cookies").exists())

    def test_symlink_escape_in_browser_cache_is_ignored(self) -> None:
        import tempfile
        from pathlib import Path
        from scripts.ops.cleanup import prune_browser_caches

        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "keep.txt").write_text("keep", encoding="utf-8")
            prof = Path(tmp) / "profile"
            (prof / "Default").mkdir(parents=True)
            try:
                (prof / "Default" / "Cache").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("symlink not supported")
            res = prune_browser_caches([prof], active_profiles=set(), apply=True)
            self.assertEqual(res["browser_cache_dirs"], 0)
            self.assertTrue((outside / "keep.txt").exists())


if __name__ == "__main__":
    unittest.main()
