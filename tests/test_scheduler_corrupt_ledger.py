import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from core.candidates import CandidateRegistry, run_scheduler_tick


class CorruptLedgerTests(unittest.TestCase):
    def test_corrupt_ledger_blocks_candidate_and_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            reg.create_candidate(candidate_id='MK-0001', is_owner=True, full_name='Owner', email='one@example.com')
            reg.create_candidate(candidate_id='MK-0002', full_name='Second', email='two@example.com', authorization={'status': 'approved'})
            for cid in ('MK-0001', 'MK-0002'):
                reg.upsert_schedule(cid, enabled=True, timezone_name='UTC', mode='dry_run')
            reg.get_context('MK-0001').csv_path.write_bytes(b'\xff\xfe')
            executed = []
            results = run_scheduler_tick(
                reg,
                now_utc=datetime(2026, 12, 18, 12, tzinfo=timezone.utc),
                executor=lambda ctx, _: (executed.append(ctx.candidate_id), 0)[1],
            )
            self.assertEqual(results[0]['reason'], 'application_ledger_unreadable')
            self.assertFalse(results[0]['executed'])
            self.assertEqual(executed, ['MK-0002'])
