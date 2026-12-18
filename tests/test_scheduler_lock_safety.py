import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.candidates import CandidateRegistry, run_scheduler_tick

class SchedulerLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.reg = CandidateRegistry(data_dir=root / 'data', repo_root=root)
        self.reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True)
        self.reg.upsert_schedule('MK-0001', enabled=True, start_hour=0, end_hour=23, timezone_name='UTC', mode='dry_run')

    def test_overlapping_tick_does_not_execute(self):
        nested = []
        def execute(ctx, sched):
            nested.extend(run_scheduler_tick(self.reg, executor=lambda *_: self.fail('overlap executed')))
            return 0
        run_scheduler_tick(self.reg, executor=execute)
        self.assertEqual(nested[0]['reason'], 'scheduler_locked')

    def test_live_gate_revocation_does_not_launch_dry_run(self):
        self.reg.upsert_schedule('MK-0001', enabled=True, start_hour=0, end_hour=23, timezone_name='UTC', mode='live')
        with patch('core.candidates.context.CandidateContext.can_submit', side_effect=[(True, 'approved'), (False, 'revoked')]), patch('core.candidates.scheduler.subprocess.run') as runner:
            result = run_scheduler_tick(self.reg)
        runner.assert_not_called()
        self.assertEqual(result[0]['reason'], 'revoked')
