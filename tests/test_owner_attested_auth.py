"""Tests for OWNER_ATTESTED authorization semantics, revocation priority, and safety gates."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile

from core.candidates.context import CandidateContext, HARD_BLOCK_STATUSES, VALID_AUTH_MODES
from core.candidates.storage import CandidateRegistry


def _make_valid_owner_attested_auth(cid: str, **overrides) -> dict:
    auth = {
        "candidateId": cid,
        "status": "approved",
        "authorizationMode": "owner_attested",
        "ownerVerifiedLive": True,
        "ownerAttestation": {
            "attestedBy": "MK-0001",
            "attestedAt": "2026-12-30T10:30:00+05:30",
            "basis": "explicit_owner_instruction_phase6",
            "scope": "job_search_preparation_and_authorized_management",
        },
        "candidateConsent": {
            "status": "scoped",
            "candidateSignedConfirmation": False,
        },
    }
    auth.update(overrides)
    return auth


class TestOwnerAttestedAuth(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.reg = CandidateRegistry(data_dir=self.root / "data", repo_root=self.root / "repo")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _create_non_owner(self, auth: dict, *, live_apply_allowed: bool = True) -> tuple[str, CandidateContext]:
        rec = self.reg.create_candidate(
            full_name="Test Candidate",
            email="test@example.com",
            authorization=auth,
            live_apply_allowed=live_apply_allowed,
        )
        cid = rec["candidate_id"]
        # Ensure candidateId in file matches unless explicitly testing mismatch
        return cid, self.reg.get_context(cid)

    def test_constants_defined(self) -> None:
        self.assertIn("revoked", HARD_BLOCK_STATUSES)
        self.assertIn("suspended", HARD_BLOCK_STATUSES)
        self.assertIn("archived", HARD_BLOCK_STATUSES)
        self.assertEqual(VALID_AUTH_MODES, frozenset({"candidate_signed", "owner_attested"}))

    def test_owner_attested_valid(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002"))
        # Ensure file candidateId matches created cid
        auth = ctx.load_authorization()
        auth["candidateId"] = cid
        ctx.authorization_path.write_text(json.dumps(auth), encoding="utf-8")

        ok, reason = ctx.authorization_is_valid()
        self.assertTrue(ok)
        self.assertEqual(reason, "owner_attested")

        can, can_reason = ctx.can_submit(send=True)
        self.assertTrue(can)
        self.assertEqual(can_reason, "approved")

    def test_missing_or_incomplete_owner_attestation_fails_can_submit(self) -> None:
        # Missing ownerAttestation dict
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002", ownerAttestation=None))
        auth = ctx.load_authorization()
        auth["candidateId"] = cid
        ctx.authorization_path.write_text(json.dumps(auth), encoding="utf-8")

        ok, reason = ctx.authorization_is_valid()
        self.assertTrue(ok)
        self.assertEqual(reason, "owner_attested")

        can, can_reason = ctx.can_submit(send=True)
        self.assertFalse(can)
        self.assertIn("owner_attestation", can_reason)

        # Missing attestedBy
        auth["ownerAttestation"] = {"attestedBy": "", "attestedAt": "2026-12-30T10:30:00+05:30"}
        ctx.authorization_path.write_text(json.dumps(auth), encoding="utf-8")
        can, can_reason = ctx.can_submit(send=True)
        self.assertFalse(can)
        self.assertEqual(can_reason, "owner_attestation_incomplete")

        # Invalid ISO attestedAt
        auth["ownerAttestation"] = {"attestedBy": "MK-0001", "attestedAt": "not-a-timestamp"}
        ctx.authorization_path.write_text(json.dumps(auth), encoding="utf-8")
        can, can_reason = ctx.can_submit(send=True)
        self.assertFalse(can)
        self.assertEqual(can_reason, "owner_attestation_invalid_timestamp")

    def test_invalid_authorization_mode_fails(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002", authorizationMode="magic_mode"))
        ok, reason = ctx.authorization_is_valid()
        self.assertFalse(ok)
        self.assertEqual(reason, "authorization_invalid_mode")

    def test_revocation_in_db_always_wins(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002"))
        self.reg.update_candidate(cid, authorization_status="revoked")
        ctx_after = self.reg.get_context(cid)

        ok, reason = ctx_after.authorization_is_valid()
        self.assertFalse(ok)
        self.assertEqual(reason, "authorization_revoked")

        can, can_reason = ctx_after.can_submit(send=True)
        self.assertFalse(can)
        self.assertFalse(ctx_after.live_apply_allowed)
        self.assertFalse(ctx_after.load_authorization().get("ownerVerifiedLive"))

    def test_revocation_in_file_always_wins(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002"))
        auth = ctx.load_authorization()
        auth["status"] = "revoked"
        ctx.authorization_path.write_text(json.dumps(auth), encoding="utf-8")

        ok, reason = ctx.authorization_is_valid()
        self.assertFalse(ok)
        self.assertEqual(reason, "authorization_revoked")

        can, can_reason = ctx.can_submit(send=True)
        self.assertFalse(can)
        self.assertEqual(can_reason, "authorization_revoked")

    def test_revoked_at_marker_always_wins(self) -> None:
        cid, ctx = self._create_non_owner(
            _make_valid_owner_attested_auth("MK-0002", revokedAt="2026-12-30T11:00:00+00:00")
        )
        ok, reason = ctx.authorization_is_valid()
        self.assertFalse(ok)
        self.assertEqual(reason, "authorization_revoked")

    def test_revocation_in_candidate_consent_always_wins(self) -> None:
        cid, ctx = self._create_non_owner(
            _make_valid_owner_attested_auth(
                "MK-0002",
                candidateConsent={"status": "revoked", "candidateSignedConfirmation": False},
            )
        )
        ok, reason = ctx.authorization_is_valid()
        self.assertFalse(ok)
        self.assertEqual(reason, "authorization_revoked")

    def test_expired_timestamp_fails(self) -> None:
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002", expiresAt=past))
        ok, reason = ctx.authorization_is_valid()
        self.assertFalse(ok)
        self.assertEqual(reason, "authorization_expired")

        can, can_reason = ctx.can_submit(send=True)
        self.assertFalse(can)
        self.assertEqual(can_reason, "authorization_expired")

    def test_stop_always_wins_candidate_and_global(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002"))
        # Candidate STOP file
        ctx.stop_file.write_text("stop\n", encoding="utf-8")
        can, can_reason = ctx.can_submit(send=True)
        self.assertFalse(can)
        self.assertEqual(can_reason, "candidate_stopped")
        ctx.stop_file.unlink()

        # Global STOP file passed via global_root
        global_root = self.root / "global_root"
        global_root.mkdir(parents=True, exist_ok=True)
        (global_root / "STOP").write_text("global stop\n", encoding="utf-8")
        can, can_reason = ctx.can_submit(send=True, global_root=global_root)
        self.assertFalse(can)
        self.assertEqual(can_reason, "candidate_stopped")

    def test_candidate_signature_on_file_stays_false_for_owner_attested(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002"))
        summary = self.reg.readiness_summary(cid)
        self.assertEqual(summary["authorization_mode"], "owner_attested")
        self.assertFalse(summary["candidate_signature_on_file"])

        # True when authorizationMode == candidate_signed
        cid2, _ = self._create_non_owner(
            _make_valid_owner_attested_auth("MK-0003", authorizationMode="candidate_signed")
        )
        summary2 = self.reg.readiness_summary(cid2)
        self.assertEqual(summary2["authorization_mode"], "candidate_signed")
        self.assertTrue(summary2["candidate_signature_on_file"])

    def test_revocation_cannot_be_silently_overwritten_in_update_candidate(self) -> None:
        cid, ctx = self._create_non_owner(_make_valid_owner_attested_auth("MK-0002"))
        self.reg.update_candidate(cid, authorization_status="revoked")

        with self.assertRaises(ValueError):
            self.reg.update_candidate(cid, authorization_status="approved")

        with self.assertRaises(ValueError):
            self.reg.update_candidate(cid, authorization={"status": "approved"})

        with self.assertRaises(ValueError):
            self.reg.update_candidate(cid, authorization_status="owner_attested")

        # Explicit force_reset=True allows override
        updated = self.reg.update_candidate(cid, authorization_status="approved", force_reset=True)
        self.assertEqual(updated["authorization_status"], "approved")


if __name__ == "__main__":
    unittest.main()
