import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.candidates import CandidateRegistry
from scripts.web.web_server import _candidate_action

class DashboardLaunchReportingTests(unittest.TestCase):
    def test_launch_reports_unverified_and_spawn_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            reg = CandidateRegistry(data_dir=Path(temp) / 'data', repo_root=Path(temp))
            reg.create_candidate(full_name='Synthetic', candidate_id='MK-0002')
            with patch('scripts.web.web_server.subprocess.Popen'):
                result = _candidate_action(reg, 'MK-0002', 'dry_run')
            self.assertTrue(result['ok'])
            self.assertIn('outcome unverified', result['message'].lower())
            with patch('scripts.web.web_server.subprocess.Popen', side_effect=OSError('synthetic')):
                result = _candidate_action(reg, 'MK-0002', 'dry_run')
            self.assertFalse(result['ok'])
            self.assertIn('launch failed', result['message'].lower())
