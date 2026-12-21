import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from core.candidates import CandidateRegistry, run_scheduler_tick

class SchedulerTimeoutTests(unittest.TestCase):
    def test_timeout_recorded_and_next_candidate_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root/'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Owner', email='one@example.com')
            reg.create_candidate(candidate_id='MK-0002', full_name='Second', email='two@example.com', authorization={'status':'approved'})
            for cid in ('MK-0001','MK-0002'):
                reg.upsert_schedule(cid, enabled=True, timezone_name='UTC', mode='dry_run')
            with patch('core.candidates.scheduler.subprocess.run', side_effect=[subprocess.TimeoutExpired('runner', 600), SimpleNamespace(returncode=0)]) as run:
                results=run_scheduler_tick(reg, now_utc=datetime(2026, 12, 18, 12, tzinfo=timezone.utc))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(results[0]['reason'], 'runner_timeout')
            self.assertTrue(results[1]['executed'])
            self.assertEqual(reg.get_schedule('MK-0001')['last_result']['reason'], 'runner_timeout')
            self.assertEqual(reg.get_candidate('MK-0001')['status'], 'paused')
