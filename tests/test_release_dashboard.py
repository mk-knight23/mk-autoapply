"""Aggregate evidence is separate from unknown attempts."""
import tempfile
import unittest
from pathlib import Path

from core.candidates import CandidateRegistry


class DashboardCounts(unittest.TestCase):
    def test_distinguish_uncertain_attempts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            reg = CandidateRegistry(data_dir=root / "data", repo_root=root)
            reg.create_candidate(candidate_id="MK-0002", full_name="Synthetic", email="test@example.org")
            ctx = reg.get_context("MK-0002")
            ctx.csv_path.write_text("status\nsubmitted\nsubmission_unknown\nfailed\nskipped\n")
            summary = reg.readiness_summary("MK-0002")
            self.assertEqual([summary[k] for k in ("total_events", "submitted_count", "unknown_count")], [4, 1, 1])
