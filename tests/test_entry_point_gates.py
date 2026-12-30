"""Entry-point gate tests for portal_batch.py and direct_apply_pass.py."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.candidates import CandidateContext
from scripts.ops import direct_apply_pass
from scripts.tools import portal_batch


def _make_real_candidate(
    root: Path,
    candidate_id: str = "MK-0002",
    *,
    auth_status: str = "approved",
    owner_verified: bool = True,
    live_apply_allowed: bool = True,
) -> CandidateContext:
    ws = root / "candidates" / candidate_id
    ctx = CandidateContext.from_workspace(
        candidate_id,
        ws,
        is_owner=False,
        display_name="Test Candidate",
        authorization_status=auth_status,
        live_apply_allowed=live_apply_allowed,
        cdp_port=9333,
    )
    ctx.ensure_directories()
    auth = {
        "candidateId": candidate_id,
        "status": auth_status,
        "ownerVerifiedLive": owner_verified,
    }
    ctx.authorization_path.write_text(json.dumps(auth), encoding="utf-8")
    return ctx


class PortalBatchEntryPointGatesTest(unittest.TestCase):
    def test_stop_active_fails_closed_before_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = _make_real_candidate(root)
            (root / "STOP").touch()
            argv = [
                "portal_batch.py", "simplyhired", "US",
                "--candidate", ctx.candidate_id,
                "--data-dir", str(root),
                "--config", "unused.yaml",
                "--send",
            ]
            with patch.object(portal_batch, "ROOT", root), \
                 patch.object(portal_batch.sys, "argv", argv), \
                 patch.object(portal_batch, "load_yaml", return_value={}), \
                 patch.object(portal_batch, "resolve_candidate_context", return_value=ctx), \
                 patch.object(portal_batch, "indeed_process_active", return_value=False), \
                 patch.object(portal_batch, "get_context") as browser:
                self.assertEqual(portal_batch.main(), 2)
            browser.assert_not_called()

    def test_revoked_authorization_fails_closed_before_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = _make_real_candidate(root, auth_status="revoked")
            argv = [
                "portal_batch.py", "simplyhired", "US",
                "--candidate", ctx.candidate_id,
                "--data-dir", str(root),
                "--config", "unused.yaml",
                "--send",
            ]
            with patch.object(portal_batch, "ROOT", root), \
                 patch.object(portal_batch.sys, "argv", argv), \
                 patch.object(portal_batch, "load_yaml", return_value={}), \
                 patch.object(portal_batch, "resolve_candidate_context", return_value=ctx), \
                 patch.object(portal_batch, "indeed_process_active", return_value=False), \
                 patch.object(portal_batch, "get_context") as browser:
                self.assertEqual(portal_batch.main(), 2)
            browser.assert_not_called()

    def test_allowlist_block_fails_closed_before_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = _make_real_candidate(root)
            (root / "campaign_allowlist.json").write_text(
                json.dumps({"allowed": ["MK-9999"]}), encoding="utf-8"
            )
            argv = [
                "portal_batch.py", "simplyhired", "US",
                "--candidate", ctx.candidate_id,
                "--data-dir", str(root),
                "--config", "unused.yaml",
                "--send",
            ]
            with patch.object(portal_batch, "ROOT", root), \
                 patch.object(portal_batch.sys, "argv", argv), \
                 patch.object(portal_batch, "load_yaml", return_value={}), \
                 patch.object(portal_batch, "resolve_candidate_context", return_value=ctx), \
                 patch.object(portal_batch, "indeed_process_active", return_value=False), \
                 patch.object(portal_batch, "get_context") as browser:
                self.assertEqual(portal_batch.main(), 3)
            browser.assert_not_called()

    def test_incomplete_profile_blocked_by_live_gate_on_send(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = _make_real_candidate(root)
            argv = [
                "portal_batch.py", "simplyhired", "US",
                "--candidate", ctx.candidate_id,
                "--data-dir", str(root),
                "--config", "unused.yaml",
                "--send",
            ]
            with patch.object(portal_batch, "ROOT", root), \
                 patch.object(portal_batch.sys, "argv", argv), \
                 patch.object(portal_batch, "load_yaml", return_value={}), \
                 patch.object(portal_batch, "resolve_candidate_context", return_value=ctx), \
                 patch.object(portal_batch, "indeed_process_active", return_value=False), \
                 patch.object(portal_batch, "get_context") as browser:
                self.assertEqual(portal_batch.main(), 2)
            browser.assert_not_called()

    def test_authorize_submission_fails_closed_on_allowlist_and_live_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = _make_real_candidate(root)
            with patch.object(portal_batch, "resolve_candidate_context", return_value=ctx), \
                 patch.object(portal_batch, "candidate_policy", return_value={}), \
                 patch.object(portal_batch, "indeed_process_active", return_value=False):
                # Incomplete profile -> live_gate denies
                self.assertFalse(portal_batch.authorize_submission(ctx, root, root, {}, ctx.load_profile(), ctx.load_answers()))
                # Even if live_gate passes, allowlist denies
                (root / "campaign_allowlist.json").write_text(
                    json.dumps({"allowed": ["MK-9999"]}), encoding="utf-8"
                )
                with patch.object(portal_batch.live_gate, "live_gate", return_value=(True, "ok")):
                    self.assertFalse(portal_batch.authorize_submission(ctx, root, root, {}, ctx.load_profile(), ctx.load_answers()))


class DirectApplyPassEntryPointGatesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._env_backup = {
            k: os.environ.get(k)
            for k in ("MK_CANDIDATE_ID", "MK_CANDIDATE_STOP_FILE", "MK_EVIDENCE_DIR")
        }

    def tearDown(self) -> None:
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _write_config(self, root: Path) -> Path:
        cfg = root / "config.yaml"
        cfg.write_text("target_roles: []\n", encoding="utf-8")
        return cfg

    def test_global_stop_exits_before_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self._write_config(root)
            (root / "STOP").touch()
            argv = ["direct_apply_pass.py", "--config", str(cfg)]
            with patch.object(direct_apply_pass, "ROOT", root), \
                 patch.object(direct_apply_pass.sys, "argv", argv), \
                 patch.dict(os.environ, {"MK_CANDIDATE_ID": ""}, clear=False), \
                 patch.object(direct_apply_pass, "get_context") as browser:
                self.assertEqual(direct_apply_pass.main(), 0)
            browser.assert_not_called()

    def test_candidate_stop_exits_before_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self._write_config(root)
            ctx = _make_real_candidate(root)
            ctx.stop_file.touch()
            argv = [
                "direct_apply_pass.py", "--config", str(cfg),
                "--candidate", ctx.candidate_id,
                "--data-dir", str(root),
                "--send",
            ]
            with patch.object(direct_apply_pass, "ROOT", root), \
                 patch.object(direct_apply_pass.sys, "argv", argv), \
                 patch.object(direct_apply_pass, "resolve_candidate_context", return_value=ctx), \
                 patch.object(direct_apply_pass, "get_context") as browser:
                self.assertEqual(direct_apply_pass.main(), 0)
            browser.assert_not_called()

    def test_revoked_candidate_via_env_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self._write_config(root)
            ctx = _make_real_candidate(root, auth_status="revoked")
            argv = ["direct_apply_pass.py", "--config", str(cfg), "--data-dir", str(root), "--send"]
            with patch.object(direct_apply_pass, "ROOT", root), \
                 patch.object(direct_apply_pass.sys, "argv", argv), \
                 patch.dict(os.environ, {"MK_CANDIDATE_ID": ctx.candidate_id}, clear=False), \
                 patch.object(direct_apply_pass, "resolve_candidate_context", return_value=ctx), \
                 patch.object(direct_apply_pass, "get_context") as browser:
                self.assertEqual(direct_apply_pass.main(), 2)
            browser.assert_not_called()

    def test_send_without_candidate_runs_owner_pre_dispatch_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self._write_config(root)
            owner = CandidateContext.for_legacy_owner(root)
            owner.authorization_path.write_text(
                json.dumps({"candidateId": "MK-0001", "status": "revoked"}), encoding="utf-8"
            )
            argv = ["direct_apply_pass.py", "--config", str(cfg), "--data-dir", str(root), "--send"]
            with patch.object(direct_apply_pass, "ROOT", root), \
                 patch.object(direct_apply_pass.sys, "argv", argv), \
                 patch.dict(os.environ, {"MK_CANDIDATE_ID": ""}, clear=False), \
                 patch.object(direct_apply_pass, "resolve_candidate_context", return_value=owner), \
                 patch("core.candidates.live_gate.allowlist_blocks", return_value=False), \
                 patch.object(direct_apply_pass, "get_context") as browser:
                self.assertEqual(direct_apply_pass.main(), 2)
            browser.assert_not_called()

    def test_allowlist_blocks_direct_apply_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self._write_config(root)
            ctx = _make_real_candidate(root)
            (root / "campaign_allowlist.json").write_text(
                json.dumps({"allowed": ["MK-9999"]}), encoding="utf-8"
            )
            argv = [
                "direct_apply_pass.py", "--config", str(cfg),
                "--candidate", ctx.candidate_id,
                "--data-dir", str(root),
                "--send",
            ]
            with patch.object(direct_apply_pass, "ROOT", root), \
                 patch.object(direct_apply_pass.sys, "argv", argv), \
                 patch.object(direct_apply_pass, "resolve_candidate_context", return_value=ctx), \
                 patch.object(direct_apply_pass, "get_context") as browser:
                self.assertEqual(direct_apply_pass.main(), 3)
            browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
