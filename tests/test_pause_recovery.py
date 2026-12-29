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
        kwargs = release.call_args.kwargs
        self.assertEqual(kwargs.get("job_id"), "fixture")
        self.assertEqual(kwargs.get("url"), "https://example.invalid/job")
        apply.assert_not_called()
        self.assertEqual(result["submitted"], 0)

    def test_candidate_pause_marker_is_honored_with_global_root(self):
        """A PAUSE file in the candidate workspace must still block dispatch."""
        from core.candidates.context import CandidateContext

        ws = self.root / "candidate"
        live = self.root / "live"
        live.mkdir()
        ctx = CandidateContext(
            candidate_id="MK-0002", workspace_dir=ws, is_owner=False, display_name="x",
            authorization_status="approved", live_apply_allowed=True, cdp_port=9223,
            profile_path=ws / "profile.json", preferences_path=ws / "prefs.yaml",
            answers_path=ws / "answers.json", authorization_path=ws / "authorization.json",
            resumes_dir=ws / "resumes", cover_letters_dir=ws / "cl", browser_data_dir=ws / "bd",
            queues_dir=ws / "q", queue_state_path=ws / "qs.json", csv_path=ws / "applications.csv",
            logs_dir=ws / "logs", unknown_questions_path=ws / "logs/u.json",
            claims_dir=ws / "logs/c", evidence_dir=ws / "logs/e", reports_dir=ws / "logs/r",
            stop_file=ws / "STOP", default_resume_path=ws / "r.pdf",
        )
        with patch.dict(os.environ, {"MK_CANDIDATE_STOP_FILE": "", "MK_PAUSE": "0"}):
            self.assertFalse(ctx.is_stopped(live))
            (ws / "PAUSE").touch()
            self.assertTrue(ctx.is_stopped(live))
            (ws / "PAUSE").unlink()
            (ws / "STOP").touch()
            self.assertTrue(ctx.is_stopped(live))
