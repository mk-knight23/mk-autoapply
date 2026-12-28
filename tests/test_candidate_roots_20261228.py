"""Multi-candidate data-root resolution (canonical + legacy dot-root)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.candidates import storage


class CandidateRootsTest(unittest.TestCase):
    def test_canonical_only_when_no_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            with mock.patch.dict(os.environ, {"MK_DATA_DIR": ""}), mock.patch.object(
                storage.Path, "home", return_value=home
            ):
                roots = storage.candidate_data_roots(repo_root=tmp)
            self.assertEqual(len(roots), 1)
            self.assertEqual(roots[0], (Path(tmp).resolve().parent / "mk-autoapply-data").resolve())

    def test_legacy_dot_root_appended_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            (home / ".mk-autoapply-data" / "candidates").mkdir(parents=True)
            canonical = Path(tmp) / "data"
            with mock.patch.dict(os.environ, {"MK_DATA_DIR": str(canonical)}), mock.patch.object(
                storage.Path, "home", return_value=home
            ):
                roots = storage.candidate_data_roots(repo_root=tmp)
            self.assertEqual(roots[0], canonical.resolve())
            self.assertEqual(len(roots), 2)
            self.assertEqual(roots[1], (home / ".mk-autoapply-data").resolve())

    def test_legacy_equals_canonical_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            (home / ".mk-autoapply-data" / "candidates").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"MK_DATA_DIR": str(home / ".mk-autoapply-data")}), mock.patch.object(
                storage.Path, "home", return_value=home
            ):
                roots = storage.candidate_data_roots(repo_root=tmp)
            self.assertEqual(len(roots), 1)

    def test_home_non_dot_root_included_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            (home / "mk-autoapply-data").mkdir(parents=True)
            (home / "mk-autoapply-data" / "registry.sqlite").write_bytes(b"")
            canonical = Path(tmp) / "data"
            with mock.patch.dict(os.environ, {"MK_DATA_DIR": str(canonical)}), mock.patch.object(
                storage.Path, "home", return_value=home
            ):
                roots = storage.candidate_data_roots(repo_root=tmp)
            self.assertEqual(roots[0], canonical.resolve())
            self.assertEqual(len(roots), 2)
            self.assertEqual(roots[1], (home / "mk-autoapply-data").resolve())


if __name__ == "__main__":
    unittest.main()
