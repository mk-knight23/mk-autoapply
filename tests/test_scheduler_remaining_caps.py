import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime, timezone
from core.candidates import CandidateRegistry, run_scheduler_tick

class SchedulerRemainingCapsTests(unittest.TestCase):
    def test_runner_limit_respects_remaining_across_platforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root/'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True, daily_limit=3)
            ctx = reg.get_context('MK-0001')
            ctx.csv_path.write_text('timestamp,status\n2026-12-18T10:00:00+00:00,submitted\n2026-12-18T11:00:00+00:00,submitted\n')
            reg.upsert_schedule('MK-0001', enabled=True, timezone_name='UTC', mode='live', daily_limit=3, weekly_limit=10, allowed_platforms=['ats','indeed'])
            with patch('core.candidates.scheduler.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run:
                run_scheduler_tick(reg, now_utc=datetime(2026,12,18,12,tzinfo=timezone.utc))
            cmd = run.call_args.args[0]
            self.assertEqual(int(cmd[cmd.index('--limit')+1]), 1)
            self.assertEqual(len(cmd[cmd.index('--platform')+1].split(',')), 1)

    def test_weekly_remaining_caps_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root/'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True)
            reg.get_context('MK-0001').csv_path.write_text('timestamp,status\n2026-12-17T10:00:00+00:00,submitted\n2026-12-17T11:00:00+00:00,submitted\n')
            reg.upsert_schedule('MK-0001', enabled=True, timezone_name='UTC', mode='live', daily_limit=10, weekly_limit=3, allowed_platforms=['ats'])
            with patch('core.candidates.scheduler.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run:
                run_scheduler_tick(reg, now_utc=datetime(2026,12,18,12,tzinfo=timezone.utc))
            cmd=run.call_args.args[0]
            self.assertEqual(int(cmd[cmd.index('--limit')+1]), 1)

    def test_live_all_alias_cannot_bypass_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root/'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True)
            reg.upsert_schedule('MK-0001', enabled=True, timezone_name='UTC', mode='live', allowed_platforms=['all'])
            with patch('core.candidates.scheduler.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run:
                result = run_scheduler_tick(reg, now_utc=datetime(2026,12,18,12,tzinfo=timezone.utc))
            run.assert_not_called()
            self.assertEqual(result[0]['reason'], 'aggregate_platform_not_supported_for_live_schedule')

    def test_naive_submission_time_blocks_live_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            reg=CandidateRegistry(data_dir=root/'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True)
            reg.get_context('MK-0001').csv_path.write_text('timestamp,status\n2026-12-18T10:00:00,submitted\n')
            reg.upsert_schedule('MK-0001', enabled=True, timezone_name='Asia/Kolkata', mode='live', allowed_platforms=['ats'])
            with patch('core.candidates.scheduler.subprocess.run') as run:
                results=run_scheduler_tick(reg, now_utc=datetime(2026,12,18,12,tzinfo=timezone.utc))
            run.assert_not_called()
            self.assertEqual(results[0]['reason'], 'submission_timestamp_unverifiable')

    def test_aware_timestamp_counted_in_candidate_timezone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            reg=CandidateRegistry(data_dir=root/'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True)
            reg.get_context('MK-0001').csv_path.write_text('timestamp,status\n2026-12-17T23:30:00+00:00,submitted\n')
            reg.upsert_schedule('MK-0001', enabled=True, timezone_name='Asia/Kolkata', mode='live', daily_limit=1, allowed_platforms=['ats'])
            with patch('core.candidates.scheduler.subprocess.run') as run:
                results=run_scheduler_tick(reg, now_utc=datetime(2026,12,18,12,tzinfo=timezone.utc))
            run.assert_not_called()
            self.assertIn('limit_reached', results[0]['reason'])

    def test_invalid_live_timezone_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Synthetic', email='x@example.com', live_apply_allowed=True)
            reg.upsert_schedule('MK-0001', enabled=True, timezone_name='Invalid/Timezone', mode='live', allowed_platforms=['ats'])
            with patch('core.candidates.scheduler.subprocess.run') as run:
                result = run_scheduler_tick(reg)
            run.assert_not_called()
            self.assertEqual(result[0]['reason'], 'invalid_timezone')
