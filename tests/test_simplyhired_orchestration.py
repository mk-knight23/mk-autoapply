"""SimplyHired dispatch preserves candidate isolation and one total target."""
import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.candidates.context import CandidateContext
from core.runner.simplyhired import run_country_batches


class SimplyHiredOrchestrationTest(unittest.TestCase):
    def test_remaining_target_and_candidate_context_flow_to_each_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = CandidateContext.from_workspace('MK-0002', root / 'candidate', cdp_port=9333)
            ctx.ensure_directories()
            calls = []
            def execute(command, **kwargs):
                calls.append(command)
                with ctx.csv_path.open('a', newline='', encoding='utf-8') as fh:
                    writer = csv.DictWriter(fh, fieldnames=['platform', 'status'])
                    if fh.tell() == 0:
                        writer.writeheader()
                    for _ in range(2):
                        writer.writerow({'platform': 'simplyhired', 'status': 'submitted'})
                return SimpleNamespace(returncode=0)
            outcome = run_country_batches(ctx, ['US', 'CA'], target=5, send=True, data_dir=root / 'data', root=root, execute=execute)
            self.assertEqual(outcome, (0, 4))
            self.assertEqual([c[c.index('--target') + 1] for c in calls], ['5', '3'])
            for command in calls:
                self.assertEqual(command[command.index('--candidate') + 1], 'MK-0002')
                self.assertEqual(command[command.index('--data-dir') + 1], str(root / 'data'))
                self.assertIn('--send', command)

    def test_stopped_candidate_does_not_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = CandidateContext.from_workspace('MK-0002', root / 'candidate')
            ctx.ensure_directories()
            ctx.stop_file.touch()
            calls = []
            outcome = run_country_batches(ctx, ['US'], target=1, send=False, data_dir=root / 'data', root=root, execute=lambda *a, **k: calls.append(a))
            self.assertEqual(calls, [])
            self.assertEqual(outcome, (2, 0))

    def test_blocked_batch_stops_other_countries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = CandidateContext.from_workspace('MK-0002', root / 'candidate')
            ctx.ensure_directories()
            calls = []
            def blocked(command, **kwargs):
                calls.append(command)
                return SimpleNamespace(returncode=2)
            result = run_country_batches(ctx, ['US', 'CA'], target=100, send=True, data_dir=root / 'data', root=root, execute=blocked)
            self.assertEqual(result, (2, 0))
            self.assertEqual(len(calls), 1)
