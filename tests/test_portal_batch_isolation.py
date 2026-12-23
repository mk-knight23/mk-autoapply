import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from scripts.tools.portal_batch import load_done, should_release_claim, execution_stopped, ledger_status, build_throttle, candidate_policy, indeed_process_active
from scripts.tools import portal_batch

class PortalBatchIsolationTest(unittest.TestCase):
    def test_indeed_process_detection_fails_closed_and_ignores_unrelated_command(self):
        from subprocess import CalledProcessError
        with patch.object(portal_batch.subprocess, 'check_output', return_value='123 /usr/bin/python scripts/run.py --platform indeed --send\n'):
            self.assertTrue(indeed_process_active())
        with patch.object(portal_batch.subprocess, 'check_output', return_value='123 /usr/bin/python scripts/run.py --platform=ziprecruiter --send\n'):
            self.assertFalse(indeed_process_active())
        with patch.object(portal_batch.subprocess, 'check_output', return_value='124 /usr/bin/python scripts/ops/supervise.py --platform=indeed\n'):
            self.assertTrue(indeed_process_active())
        with patch.object(portal_batch.subprocess, 'check_output', side_effect=CalledProcessError(1, 'ps')):
            self.assertTrue(indeed_process_active())

    def test_active_indeed_blocks_live_batch_before_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence',
                workspace_dir=root, is_stopped=lambda root: False, can_submit=lambda **kwargs: (True, 'approved'))
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'synthetic.yaml', '--send']
            with patch.object(portal_batch, 'ROOT', root), patch.object(portal_batch.sys, 'argv', argv), \
                patch.object(portal_batch, 'load_yaml', return_value={}), \
                patch.object(portal_batch, 'resolve_candidate_context', return_value=candidate), \
                patch.object(portal_batch, 'indeed_process_active', return_value=True), \
                patch.object(portal_batch, 'get_context') as browser:
                self.assertEqual(portal_batch.main(), 2)
            browser.assert_not_called()
    def test_indeed_cooldown_fails_closed(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'logs' / 'indeed_cooldown.txt'
            self.assertFalse(portal_batch.indeed_cooldown_active(root))
            path.parent.mkdir()
            path.write_text(str(time.time() + 300))
            self.assertTrue(portal_batch.indeed_cooldown_active(root))
            path.write_text('not-a-time')
            self.assertTrue(portal_batch.indeed_cooldown_active(root))
            path.write_text('NaN')
            self.assertTrue(portal_batch.indeed_cooldown_active(root))
            path.write_text(str(time.time() - 300))
            self.assertFalse(portal_batch.indeed_cooldown_active(root))
    def test_registry_daily_limit_and_missing_nonowner_fail_closed(self):
        from core.candidates.storage import CandidateRegistry
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            cid = reg.create_candidate(full_name='Synthetic', daily_limit=2)['candidate_id']
            ctx = reg.get_context(cid)
            policy = candidate_policy(ctx, root / 'data')
            throttle = build_throttle(ctx, {'throttle': {'max_per_day': 100}}, root, policy=policy)
            self.assertEqual(throttle.max_per_day, 2)
            with self.assertRaises(ValueError):
                candidate_policy(ctx, root / 'missing')
    def test_global_and_candidate_caps_use_fresh_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = SimpleNamespace(csv_path=root / 'applications.csv', load_preferences=lambda: {'daily_limit': 1})
            from datetime import datetime
            candidate.csv_path.write_text('timestamp,status,platform\n' + datetime.now().isoformat() + ',submitted,other\n')
            throttle = build_throttle(candidate, {'throttle': {'max_per_day': 3, 'min_delay_sec': 0}}, root)
            self.assertFalse(throttle.can_apply())
    def test_ledger_is_candidate_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'applications.csv'
            path.write_text('job_id,status,reason\na,submitted,\nb,submission_unknown,\nc,skipped,modal_incomplete_after_submit\nd,failed,exception\n', encoding='utf-8')
            self.assertEqual(load_done(path), {'a', 'b', 'c', 'd'})
    def test_uncertain_outcomes_keep_claim(self):
        for status in ('submitted', 'submission_unknown', 'awaiting_submit', 'failed'):
            self.assertFalse(should_release_claim(status))
        self.assertTrue(should_release_claim('dry_run'))
        self.assertFalse(should_release_claim('skipped'))
        for status in ('skipped', 'failed', 'submission_unknown'):
            self.assertEqual(ledger_status(status, send=False), 'dry_run')
        self.assertEqual(ledger_status('submission_unknown', send=True), 'submission_unknown')
    def test_stop_and_pause_are_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence', workspace_dir=root, is_stopped=lambda root: (root / 'STOP').exists())
            self.assertFalse(execution_stopped(ctx, root))
            (root / 'PAUSE').touch()
            self.assertTrue(execution_stopped(ctx, root))
            (root / 'PAUSE').unlink()
            (root / 'STOP').touch()
            self.assertTrue(execution_stopped(ctx, root))

    def test_live_batch_refuses_unverified_profile_before_opening_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'portal_simplyhired_us.jsonl').write_text('{"job_id":"1"}\n')
            ctx = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence', workspace_dir=root, queues_dir=root, csv_path=root / 'applications.csv',
                browser_data_dir=root / 'browser', cdp_port=9333, logs_dir=root / 'logs',
                is_stopped=lambda root: False, can_submit=lambda **kwargs: (True, 'approved'),
                load_profile=lambda: {}, load_answers=lambda: {})
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'synthetic.yaml', '--send']
            with patch.object(portal_batch, 'ROOT', root), patch.object(portal_batch.sys, 'argv', argv), \
                patch.object(portal_batch, 'indeed_process_active', return_value=False), patch.object(portal_batch, 'resolve_candidate_context', return_value=ctx), patch.object(portal_batch, 'load_yaml', return_value={}), \
                patch.object(portal_batch, 'ensure_platform_profile', return_value=SimpleNamespace(ready=lambda: False)) as gate, \
                patch.object(portal_batch, 'get_context') as browser:
                self.assertEqual(portal_batch.main(), 2)
            self.assertEqual(gate.call_args.kwargs['port'], 9333)
            self.assertFalse(gate.call_args.kwargs['allow_populate'])
            browser.assert_not_called()

    def test_failed_dry_run_releases_claim_and_does_not_record_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'portal_simplyhired_us.jsonl').write_text('{"job_id":"1","company":"Synthetic"}\n')
            candidate = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence', workspace_dir=root, queues_dir=root, csv_path=root / 'applications.csv',
                browser_data_dir=root / 'browser', cdp_port=9333, logs_dir=root / 'logs',
                unknown_questions_path=root / 'unknown.json', is_stopped=lambda root: False,
                can_submit=lambda **kwargs: (True, 'dry_run'), load_profile=lambda: {}, load_answers=lambda: {})
            page = SimpleNamespace(close=lambda: None)
            @contextmanager
            def browser_context(**kwargs):
                yield SimpleNamespace(new_page=lambda: page), page
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'synthetic.yaml']
            with patch.object(portal_batch, 'ROOT', root), patch.object(portal_batch.sys, 'argv', argv), \
                patch.object(portal_batch, 'indeed_process_active', return_value=False), patch.object(portal_batch, 'resolve_candidate_context', return_value=candidate), patch.object(portal_batch, 'load_yaml', return_value={'throttle': {'min_delay_sec': 0}}), \
                patch.object(portal_batch, 'get_context', browser_context), patch.object(portal_batch, 'candidate_policy', return_value={'daily_limit': 5}), \
                patch.object(portal_batch.company_guard, 'claim_for_application', return_value=''), \
                patch.object(portal_batch.company_guard, 'release_company') as release, \
                patch.object(portal_batch, 'log_application') as log, \
                patch.object(portal_batch, 'apply_via_portal', side_effect=RuntimeError('synthetic')):
                self.assertEqual(portal_batch.main(), 0)
            release.assert_called_once()
            self.assertEqual(log.call_args.kwargs['status'], 'dry_run')

    def test_live_batch_preserves_ambiguous_claim_and_respects_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'portal_simplyhired_us.jsonl').write_text(
                '{"job_id":"1","company":"One"}\n{"job_id":"2","company":"Two"}\n{"job_id":"3","company":"Three"}\n')
            candidate = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence', workspace_dir=root, queues_dir=root, csv_path=root / 'applications.csv',
                browser_data_dir=root / 'browser', cdp_port=9333, logs_dir=root / 'logs',
                unknown_questions_path=root / 'unknown.json', is_stopped=lambda root: False,
                can_submit=lambda **kwargs: (True, 'approved'), load_profile=lambda: {}, load_answers=lambda: {}, load_preferences=lambda: {})
            page = SimpleNamespace(close=lambda: None)
            @contextmanager
            def browser_context(**kwargs):
                yield SimpleNamespace(new_page=lambda: page), page
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'synthetic.yaml', '--send', '--target', '1']
            with patch.object(portal_batch, 'ROOT', root), patch.object(portal_batch.sys, 'argv', argv), \
                patch.object(portal_batch, 'indeed_process_active', return_value=False), patch.object(portal_batch, 'resolve_candidate_context', return_value=candidate), patch.object(portal_batch, 'load_yaml', return_value={'throttle': {'min_delay_sec': 0}}), \
                patch.object(portal_batch, 'ensure_platform_profile', return_value=SimpleNamespace(ready=lambda: True)), \
                patch.object(portal_batch, 'get_context', browser_context), patch.object(portal_batch, 'candidate_policy', return_value={'daily_limit': 5}), \
                patch.object(portal_batch.company_guard, 'claim_for_application', return_value=''), \
                patch.object(portal_batch.company_guard, 'release_company') as release, \
                patch.object(portal_batch, 'log_application') as log, \
                patch.object(portal_batch, 'apply_via_portal', side_effect=[{'status':'submission_unknown'}, {'status':'submitted'}]) as apply:
                self.assertEqual(portal_batch.main(), 0)
            self.assertEqual(apply.call_count, 2)
            self.assertEqual([call.kwargs['status'] for call in log.call_args_list], ['submission_unknown', 'submitted'])
            release.assert_not_called()

    def test_stop_blocks_before_profile_and_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'STOP').touch()
            candidate = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence', workspace_dir=root, is_stopped=lambda root: (root / 'STOP').exists())
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'synthetic.yaml', '--send']
            with patch.object(portal_batch, 'ROOT', root), patch.object(portal_batch.sys, 'argv', argv), \
                patch.object(portal_batch, 'indeed_process_active', return_value=False), patch.object(portal_batch, 'resolve_candidate_context', return_value=candidate), patch.object(portal_batch, 'load_yaml', return_value={'throttle': {'min_delay_sec': 0}}), \
                patch.object(portal_batch, 'ensure_platform_profile') as gate, patch.object(portal_batch, 'get_context') as browser:
                self.assertEqual(portal_batch.main(), 2)
            gate.assert_not_called()
            browser.assert_not_called()

    def test_captcha_stops_batch_before_next_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'portal_simplyhired_us.jsonl').write_text('{"job_id":"1","company":"One"}\n{"job_id":"2","company":"Two"}\n')
            candidate = SimpleNamespace(candidate_id='MK-0002', is_owner=False, evidence_dir=root / 'evidence',
                workspace_dir=root, queues_dir=root, csv_path=root / 'applications.csv', browser_data_dir=root / 'browser',
                cdp_port=9333, logs_dir=root / 'logs', unknown_questions_path=root / 'unknown.json',
                is_stopped=lambda root: False, can_submit=lambda **kwargs: (True, 'approved'),
                load_profile=lambda: {}, load_answers=lambda: {}, load_preferences=lambda: {})
            page = SimpleNamespace(close=lambda: None)
            @contextmanager
            def browser_context(**kwargs):
                yield SimpleNamespace(new_page=lambda: page), page
            argv = ['portal_batch.py', 'simplyhired', 'US', '--candidate', 'MK-0002', '--data-dir', str(root), '--config', 'synthetic.yaml', '--send']
            with patch.object(portal_batch, 'ROOT', root), patch.object(portal_batch.sys, 'argv', argv), \
                patch.object(portal_batch, 'indeed_process_active', return_value=False), patch.object(portal_batch, 'resolve_candidate_context', return_value=candidate), \
                patch.object(portal_batch, 'load_yaml', return_value={'throttle': {'min_delay_sec': 0}}), \
                patch.object(portal_batch, 'candidate_policy', return_value={'daily_limit': 5}), \
                patch.object(portal_batch, 'ensure_platform_profile', return_value=SimpleNamespace(ready=lambda: True)), \
                patch.object(portal_batch, 'get_context', browser_context), \
                patch.object(portal_batch.company_guard, 'claim_for_application', return_value=''), \
                patch.object(portal_batch, 'log_application'), \
                patch.object(portal_batch, 'apply_via_portal', return_value={'status':'blocked', 'reason':'captcha'}) as apply:
                self.assertEqual(portal_batch.main(), 2)
            self.assertEqual(apply.call_count, 1)
            self.assertEqual(portal_batch.os.environ['MK_EVIDENCE_DIR'], str(candidate.evidence_dir))
