import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.candidates import CandidateRegistry
from core.candidates.migration import migrate_owner_to_mk0001, rollback_owner_migration


class MigrationFailClosedTests(unittest.TestCase):
    def test_existing_owner_cannot_be_force_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            reg = CandidateRegistry(data_dir=data, repo_root=root)
            reg.create_candidate(candidate_id="MK-0001", full_name="Owner", is_owner=True)
            with self.assertRaises(RuntimeError):
                migrate_owner_to_mk0001(root, data_dir=data, force=True)

    def test_partial_migration_not_reported_as_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            reg = CandidateRegistry(data_dir=data, repo_root=root)
            reg.create_candidate(candidate_id="MK-0001", full_name="Owner", is_owner=True)
            with self.assertRaises(RuntimeError):
                migrate_owner_to_mk0001(root, data_dir=data)

    def test_rollback_rejects_modified_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = migrate_owner_to_mk0001(root, data_dir=root / "data")
            (Path(result["workspace_dir"]) / "new-record.txt").write_text("preserve")
            with self.assertRaises(RuntimeError):
                rollback_owner_migration(result["manifest_path"])
            self.assertTrue((Path(result["workspace_dir"]) / "new-record.txt").exists())

    def test_migration_detects_corrupt_application_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "applications.csv").write_text("timestamp,status\n2026-01-01,submitted\n")
            real_copy = shutil.copy2

            def corrupt(src, dst, *args, **kwargs):
                result = real_copy(src, dst, *args, **kwargs)
                if Path(dst).name == "applications.csv" and "candidates" in str(dst):
                    Path(dst).write_text("timestamp,status\n2026-01-01,failed\n")
                return result

            with patch("core.candidates.migration.shutil.copy2", side_effect=corrupt):
                with self.assertRaises(RuntimeError):
                    migrate_owner_to_mk0001(root, data_dir=root / "data")
