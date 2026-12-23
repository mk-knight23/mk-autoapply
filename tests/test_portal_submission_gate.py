"""Final authorization must be checked immediately before a real submit."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from scripts.tools import portal_batch


class PortalSubmissionGateTest(unittest.TestCase):
    def test_stale_profile_or_revocation_cannot_submit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = SimpleNamespace(candidate_id='MK-0002', workspace_dir=root, csv_path=root/'app.csv',
                browser_data_dir=root/'browser', cdp_port=9333, profile_path=root/'profile.json',
                is_stopped=lambda root: False, can_submit=lambda **kw: (True, 'approved'),
                load_profile=lambda: {'name': 'original'}, load_answers=lambda: {'q':'a'})
            with patch.object(portal_batch, 'resolve_candidate_context', return_value=candidate), \
                 patch.object(portal_batch, 'candidate_policy', return_value={}), \
                 patch.object(portal_batch, 'build_throttle', return_value=SimpleNamespace(can_apply=lambda: True)), \
                 patch.object(portal_batch, 'indeed_process_active', return_value=False):
                self.assertTrue(portal_batch.authorize_submission(candidate, root, root, {}, {'name':'original'}, {'q':'a'}))
                self.assertFalse(portal_batch.authorize_submission(candidate, root, root, {}, {'name':'stale'}, {'q':'a'}))
                candidate.can_submit = lambda **kw: (False, 'revoked')
                self.assertFalse(portal_batch.authorize_submission(candidate, root, root, {}, {'name':'original'}, {'q':'a'}))
