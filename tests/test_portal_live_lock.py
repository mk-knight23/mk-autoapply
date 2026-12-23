import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.tools import portal_batch


class PortalLiveLockTests(unittest.TestCase):
    def test_same_candidate_cannot_overlap_but_other_candidate_can(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with portal_batch.portal_live_lock(root, 'MK-0002'):
                with self.assertRaises(BlockingIOError):
                    with portal_batch.portal_live_lock(root, 'MK-0002'):
                        pass
                with portal_batch.portal_live_lock(root, 'MK-0003'):
                    pass
            with portal_batch.portal_live_lock(root, 'MK-0002'):
                pass

    def test_unavailable_lock_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(portal_batch, 'fcntl', None):
            with self.assertRaises(RuntimeError):
                with portal_batch.portal_live_lock(Path(tmp), 'MK-0002'):
                    pass

    def test_live_main_refuses_when_candidate_lock_held(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'unused', '--send']
            with portal_batch.portal_live_lock(root, 'MK-0002'), patch.object(portal_batch.sys, 'argv', argv), \
                 patch.object(portal_batch, '_main') as inner:
                self.assertEqual(portal_batch.main(), 2)
            inner.assert_not_called()
