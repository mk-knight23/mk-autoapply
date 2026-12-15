"""Version single-source-of-truth tests (VERSION file + version_sync tooling)."""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("version_sync", ROOT / "scripts" / "ops" / "version_sync.py")
version_sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(version_sync)


class TestVersionStandardization(unittest.TestCase):
    def test_version_file_is_semver(self) -> None:
        v = version_sync.read_version()
        self.assertRegex(v, r"^\d+\.\d+\.\d+$")

    def test_core_version_matches_version_file(self) -> None:
        from core.version import get_version

        self.assertEqual(get_version(), version_sync.read_version())

    def test_derived_references_in_sync(self) -> None:
        problems = version_sync.check(version_sync.read_version())
        self.assertEqual(
            problems,
            [],
            "version drift — run `python scripts/ops/version_sync.py --sync` and rebuild the snapshot",
        )

    def test_bump_patch_increments_by_0_0_1(self) -> None:
        self.assertEqual(version_sync.bump_patch("1.0.0"), "1.0.1")
        self.assertEqual(version_sync.bump_patch("1.0.9"), "1.0.10")
        with self.assertRaises(SystemExit):
            version_sync.bump_patch("v1")

    def test_release_history_parsed_from_changelog(self) -> None:
        from scripts.web import build_web_data

        history = build_web_data._read_release_history(ROOT)
        self.assertTrue(history, "CHANGELOG.md has no `## [x.y.z]` headings")
        self.assertEqual(history[0]["version"], version_sync.read_version())
        self.assertRegex(history[0]["date"], r"^\d{4}-\d{2}-\d{2}$")


if __name__ == "__main__":
    unittest.main()
