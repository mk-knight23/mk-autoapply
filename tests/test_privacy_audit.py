"""Tests for the read-only privacy exposure audit."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.ops.privacy_audit import audit_repo, _is_private_path


class PrivacyAuditTests(unittest.TestCase):
    def test_private_path_classification(self):
        self.assertTrue(_is_private_path("knowledge/answers.json"))
        self.assertTrue(_is_private_path("profile.json"))
        self.assertTrue(_is_private_path("resumes/cv.pdf"))
        self.assertTrue(_is_private_path(".env"))
        self.assertTrue(_is_private_path("candidates/MK-0002/x.json"))
        self.assertFalse(_is_private_path("profile.example.json"))
        self.assertFalse(_is_private_path(".env.example"))
        self.assertFalse(_is_private_path("README.md"))

    def test_audit_detects_tracked_and_history_private_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "README.md").write_text("ok\n", encoding="utf-8")
            (repo / "profile.example.json").write_text("{}\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
            # commit and then remove a private file: tracked now clean but history exposed
            (repo / "answers.json").write_text('{"secret": "x"}\n', encoding="utf-8")
            subprocess.run(["git", "add", "answers.json"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "leak"], cwd=repo, check=True)
            (repo / "answers.json").unlink()
            subprocess.run(["git", "add", "-u"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "remove"], cwd=repo, check=True)
            rep = audit_repo(repo)
            self.assertTrue(rep["is_git"])
            self.assertEqual(rep["tracked_sensitive"], [])
            self.assertIn("answers.json", rep["history_sensitive"])
            self.assertTrue(rep["exposed"])

    def test_non_git_dir_handled(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = audit_repo(Path(tmp))
            self.assertFalse(rep["is_git"])
            self.assertFalse(rep.get("exposed", False))


if __name__ == "__main__":
    unittest.main()
