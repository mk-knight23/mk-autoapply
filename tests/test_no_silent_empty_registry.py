"""Regression tests preventing silent empty registry/directory creation on read-only checks."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.browser.profile_registry import BrowserProfileRegistry
from core.candidates.live_gate import identity_blockers
from core.candidates.storage import CandidateRegistry, default_data_dir


class NoSilentEmptyRegistryTests(unittest.TestCase):
    def test_browser_profile_registry_reads_do_not_create_missing_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            reg = BrowserProfileRegistry(missing)
            self.assertIsNone(reg.get("MK-0003"))
            self.assertEqual(reg.rows(), [])
            self.assertFalse(missing.exists())
            self.assertFalse((missing / "registry.sqlite").exists())

    def test_candidate_registry_create_false_refuses_missing_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing-data"
            with self.assertRaises(FileNotFoundError):
                CandidateRegistry(data_dir=missing, create=False)
            self.assertFalse(missing.exists())
            self.assertFalse((missing / "registry.sqlite").exists())

    def test_identity_blockers_does_not_create_missing_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-registry"
            blockers = identity_blockers(missing, "MK-0003")
            self.assertFalse(missing.exists())
            self.assertFalse((missing / "registry.sqlite").exists())
            self.assertIsInstance(blockers, list)

    def test_default_data_dir_respects_mk_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "custom-root"
            with mock.patch.dict(os.environ, {"MK_DATA_DIR": str(target)}, clear=False):
                self.assertEqual(default_data_dir(), target.resolve())


if __name__ == "__main__":
    unittest.main()
