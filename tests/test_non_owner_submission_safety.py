"""Regression tests for unverified non-owner submission authorization."""
import tempfile
import unittest
from pathlib import Path
from core.candidates import CandidateRegistry


class NonOwnerSubmissionSafetyTests(unittest.TestCase):
    def test_non_owner_id_cannot_be_registered_as_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            with self.assertRaises(ValueError):
                registry.create_candidate(candidate_id='MK-0002', is_owner=True, full_name='Synthetic Candidate')

    def test_approval_alone_does_not_enable_non_owner_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            candidate = registry.create_candidate(full_name='Synthetic Candidate', email='test@example.com', authorization={'status': 'approved'}, live_apply_allowed=True)
            context = registry.get_context(candidate['candidate_id'])
            self.assertEqual(context.can_submit(send=True), (False, 'non_owner_submission_not_verified'))
            self.assertEqual(context.can_submit(send=False), (True, 'dry_run'))
            self.assertEqual(registry.readiness_summary(candidate['candidate_id'])['execution_mode'], 'dry_run_only')

    def test_owner_verified_live_marker_enables_bound_non_owner_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            candidate = registry.create_candidate(
                full_name='Synthetic Candidate',
                email='test@example.com',
                authorization={'status': 'approved', 'candidateId': 'MK-0002', 'ownerVerifiedLive': True},
                live_apply_allowed=True,
            )
            context = registry.get_context(candidate['candidate_id'])
            self.assertEqual(context.can_submit(send=True), (True, 'approved'))
            self.assertEqual(registry.readiness_summary(candidate['candidate_id'])['execution_mode'], 'live_capable')

    def test_owner_verified_marker_must_be_bound_to_the_same_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            candidate = registry.create_candidate(
                full_name='Synthetic Candidate',
                email='test@example.com',
                authorization={'status': 'approved', 'candidateId': 'MK-9999', 'ownerVerifiedLive': True},
                live_apply_allowed=True,
            )
            context = registry.get_context(candidate['candidate_id'])
            self.assertEqual(context.can_submit(send=True), (False, 'non_owner_submission_not_verified'))

    def test_owner_verified_marker_still_requires_live_apply_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            candidate = registry.create_candidate(
                full_name='Synthetic Candidate',
                email='test@example.com',
                authorization={'status': 'approved', 'candidateId': 'MK-0002', 'ownerVerifiedLive': True},
                live_apply_allowed=False,
            )
            context = registry.get_context(candidate['candidate_id'])
            self.assertEqual(context.can_submit(send=True), (False, 'live_apply_restricted_to_dry_run'))
