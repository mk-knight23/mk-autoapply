"""Isolated late holds, unreadable controls and ambiguous application results."""

import os
import tempfile
import unittest
from contextlib import chdir, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from core.common.pause import is_paused
from scripts import run


class PauseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(chdir(self.root))
        self.stop = self.root / "candidate" / "STOP"
        self.stop.parent.mkdir()
        self.enterContext(patch.dict(os.environ, {"MK_CANDIDATE_STOP_FILE": str(self.stop), "MK_PAUSE": "0"}))

    def test_controls_are_not_cached_or_overridden(self):
        for path in (self.stop, self.stop.parent / "PAUSE", self.root / "STOP", self.root / "PAUSE"):
            self.assertFalse(is_paused())
            path.touch()
            self.assertTrue(is_paused())
            path.unlink()
        with patch.object(Path, "lstat", side_effect=PermissionError):
            self.assertTrue(is_paused())
        with patch.dict(os.environ, {"MK_PAUSE": "invalid"}):
            self.assertTrue(is_paused())
        self.stop.symlink_to("missing")
        self.assertTrue(is_paused())
        self.stop.unlink()
        self.stop.parent.rmdir()
        self.assertTrue(is_paused())

    def test_ats_stop_during_throttle_releases_unattempted_claim(self):
        throttle = Mock()
        throttle.wait.side_effect = self.stop.touch
        job = {"id": "fixture", "ats": "greenhouse", "company": "Fixture", "url": "https://example.invalid/job"}
        with patch.object(run, "_acquire_ats_lock", return_value=True), \
                patch.object(run, "read_jsonl", return_value=[job]), \
                patch.object(run, "get_context", return_value=nullcontext((None, Mock()))), \
                patch.object(run.company_guard, "claim_for_application", return_value=""), \
                patch.object(run.company_guard, "release_company") as release, \
                patch.object(run.overflow, "apply_overflow_item") as apply:
            result = run.run_ats({}, {}, {}, throttle, True, 1)
        throttle.wait.assert_called_once()
        release.assert_called_once()
        apply.assert_not_called()
        self.assertEqual(result["submitted"], 0)
