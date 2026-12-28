"""Tests for the MK Careers public intake service and candidate import."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from core.candidates import CandidateRegistry
from scripts.careers.intake_server import (
    IntakeStore,
    make_server,
    validate_submission,
)

REPO = Path(__file__).resolve().parents[1]
PDF = b"%PDF-1.4\n% minimal test resume\n%%EOF\n"
DOCX = b"PK\x03\x04fake-docx-bytes"


def _payload(**over) -> dict:
    base = {
        "submission_id": "sub-0001-abcdef",
        "full_name": "Asha Demo",
        "email": "asha.demo@example.com",
        "phone": "+91 98765 43210",
        "city": "Pune",
        "country": "India",
        "employment_status": "Employed",
        "years_experience": 5,
        "current_role": "Software Engineer",
        "desired_roles": "AI Engineer, Backend Engineer",
        "work_arrangement": "Remote",
        "linkedin": "https://www.linkedin.com/in/asha-demo",
        "github": "",
        "portfolio": "",
        "consent": True,
        "consent_version": "privacy-2026-12-28",
        "resume": {"filename": "asha.pdf", "content_type": "application/pdf", "size": len(PDF),
                   "base64": base64.b64encode(PDF).decode()},
    }
    base.update(over)
    return base


class ValidationTest(unittest.TestCase):
    def test_valid_payload_is_clean(self) -> None:
        clean, errors = validate_submission(_payload())
        self.assertEqual(errors, {})
        self.assertEqual(clean["email_norm"], "asha.demo@example.com")
        self.assertEqual(clean["years_experience"], 5.0)
        self.assertEqual(clean["resume_ext"], "pdf")
        self.assertTrue(clean["resume_raw"].startswith(b"%PDF-"))

    def test_missing_consent_rejected(self) -> None:
        _, errors = validate_submission(_payload(consent=False))
        self.assertIn("consent", errors)

    def test_bad_email_and_phone_rejected(self) -> None:
        _, errors = validate_submission(_payload(email="not-an-email", phone="123"))
        self.assertIn("email", errors)
        self.assertIn("phone", errors)

    def test_invalid_resume_type_and_magic(self) -> None:
        _, errors = validate_submission(_payload(resume={"filename": "cv.exe", "base64": ""}))
        self.assertIn("resume", errors)
        bogus = {"filename": "cv.pdf", "base64": base64.b64encode(b"not a pdf").decode()}
        _, errors = validate_submission(_payload(resume=bogus))
        self.assertIn("resume", errors)

    def test_oversize_resume_rejected(self) -> None:
        big = base64.b64encode(PDF + b"0" * (5 * 1024 * 1024 + 10)).decode()
        _, errors = validate_submission(_payload(resume={"filename": "big.pdf", "base64": big}))
        self.assertIn("resume", errors)

    def test_docx_accepted(self) -> None:
        clean, errors = validate_submission(_payload(resume={"filename": "cv.docx", "base64": base64.b64encode(DOCX).decode()}))
        self.assertEqual(errors, {})
        self.assertEqual(clean["resume_ext"], "docx")

    def test_years_out_of_range(self) -> None:
        _, errors = validate_submission(_payload(years_experience=99))
        self.assertIn("years_experience", errors)


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = IntakeStore(Path(self.tmp.name) / "intake")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_create_stores_private_resume_and_dedupes(self) -> None:
        clean, errors = validate_submission(_payload())
        self.assertEqual(errors, {})
        status, ref = self.store.create(clean)
        self.assertEqual(status, "created")
        self.assertTrue(ref.startswith("MK-C-"))
        row = self.store.get(ref)
        self.assertEqual(row["email_norm"], "asha.demo@example.com")
        resume = Path(row["resume_path"])
        self.assertTrue(resume.is_file())
        self.assertEqual(oct(resume.stat().st_mode)[-3:], "600")
        self.assertEqual(resume.name.startswith(ref), True)
        # same submission id → duplicate
        self.assertEqual(self.store.create(clean), ("duplicate_submission", ref))
        # different submission id, same email → duplicate_email
        clean2, _ = validate_submission(_payload(submission_id="sub-0002-abcdef"))
        self.assertEqual(self.store.create(clean2), ("duplicate_email", ref))

    def test_status_updates_and_stats(self) -> None:
        clean, _ = validate_submission(_payload())
        _, ref = self.store.create(clean)
        self.store.set_status(ref, "call_booked", note="call on Tuesday")
        self.assertEqual(self.store.get(ref)["status"], "call_booked")
        self.assertEqual(self.store.stats().get("call_booked"), 1)
        with self.assertRaises(ValueError):
            self.store.set_status(ref, "nonsense")
        with self.assertRaises(KeyError):
            self.store.set_status("MK-C-NOPE", "contacted")


class ServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = IntakeStore(Path(self.tmp.name) / "intake")
        self.server = make_server("127.0.0.1", 0, store=self.store, admin_token="test-token")
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _post(self, path: str, payload: dict, headers: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _get(self, path: str, headers: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health(self) -> None:
        code, body = self._get("/api/intake/health")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])

    def test_intake_creates_and_rejects_invalid(self) -> None:
        code, body = self._post("/api/intake", _payload())
        self.assertEqual(code, 201)
        self.assertTrue(body["ok"])
        self.assertTrue(body["reference"].startswith("MK-C-"))
        # duplicate submission id → 409 with same reference
        code2, body2 = self._post("/api/intake", _payload())
        self.assertEqual(code2, 409)
        self.assertTrue(body2.get("duplicate"))
        self.assertEqual(body2["reference"], body["reference"])
        # invalid → 400 with field errors
        code3, body3 = self._post("/api/intake", _payload(submission_id="sub-xyz-999999", email="bad", consent=False))
        self.assertEqual(code3, 400)
        self.assertIn("email", body3["fields"])
        self.assertIn("consent", body3["fields"])

    def test_admin_endpoints_require_token(self) -> None:
        code, _ = self._get("/api/intake/admin/list")
        self.assertEqual(code, 401)
        self._post("/api/intake", _payload())
        code2, body = self._get("/api/intake/admin/list", headers={"Authorization": "Bearer test-token"})
        self.assertEqual(code2, 200)
        self.assertEqual(len(body["items"]), 1)
        ref = body["items"][0]["reference"]
        self.assertNotIn("resume_path", body["items"][0])
        code3, body3 = self._post("/api/intake/admin/status", {"reference": ref, "status": "contacted"},
                                  headers={"Authorization": "Bearer test-token"})
        self.assertEqual(code3, 200)
        self.assertEqual(body3["item"]["status"], "contacted")
        code4, _ = self._post("/api/intake/admin/status", {"reference": ref, "status": "contacted"})
        self.assertEqual(code4, 401)


class ImportIntakeCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.intake_dir = root / "intake"
        self.data_dir = root / "data"
        self.data_dir.mkdir()
        store = IntakeStore(self.intake_dir)
        clean, errors = validate_submission(_payload())
        self.assertEqual(errors, {})
        _, self.ref = store.create(clean)
        # make a real resume file path available (store already wrote it)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, *args: str) -> tuple[int, dict]:
        env = dict(os.environ)
        env["CAREERS_INTAKE_DIR"] = str(self.intake_dir)
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "ops" / "candidates.py"), "--data-dir", str(self.data_dir), *args],
            capture_output=True, text=True, timeout=120, env=env, cwd=str(REPO),
        )
        try:
            out = json.loads(proc.stdout)
        except Exception:
            out = {"raw": proc.stdout, "err": proc.stderr}
        return proc.returncode, out

    def test_import_creates_pending_candidate_with_resume_and_is_idempotent(self) -> None:
        code, out = self._run("import-intake", self.ref)
        self.assertEqual(code, 0, out)
        self.assertTrue(out["ok"])
        cid = out["candidate_id"]
        self.assertTrue(cid.startswith("MK-000"))
        self.assertEqual(out["authorization_status"], "pending")
        self.assertTrue(out["resume_uploaded"])
        # the synthetic PDF is not parseable, so import keeps the file for manual review
        self.assertIn("stored without parsing", out.get("resume_note", ""))
        self.assertEqual(out["readiness"]["authorization_status"], "pending")
        self.assertFalse(out["readiness"]["live_apply_allowed"])
        self.assertEqual(out["readiness"]["submitted_count"], 0)

        reg = CandidateRegistry(data_dir=self.data_dir, repo_root=REPO)
        prof = reg.get_context(cid).load_profile()
        self.assertEqual(prof["intakeRef"], self.ref)
        self.assertEqual(prof["city"], "Pune")
        self.assertIn("AI Engineer", prof["targetRoles"])
        sched = reg.get_context(cid).workspace_dir / "schedule.json"
        if sched.is_file():
            data = json.loads(sched.read_text())
            self.assertFalse(data.get("enabled"))

        # second import returns the same candidate, no duplicate workspace
        code2, out2 = self._run("import-intake", self.ref)
        self.assertEqual(code2, 0, out2)
        self.assertTrue(out2["already_imported"])
        self.assertEqual(out2["candidate_id"], cid)
        self.assertEqual(len(reg.list_candidates(include_archived=True)), 1)

    def test_import_from_json_file(self) -> None:
        record = {
            "reference": "MK-C-FILE01",
            "full_name": "File Import Demo",
            "email": "file.demo@example.com",
            "phone": "+44 7000 000000",
            "city": "London",
            "country": "United Kingdom",
            "employment_status": "Between roles",
            "years_experience": 8,
            "desired_roles": "Data Engineer",
            "work_arrangement": "Hybrid",
            "consent": True,
            "consent_version": "privacy-2026-12-28",
        }
        path = Path(self.tmp.name) / "record.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        code, out = self._run("import-intake", str(path))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["candidate_id"][:6], "MK-000")
        self.assertFalse(out["resume_uploaded"])
        self.assertEqual(out["authorization_status"], "pending")

    def test_missing_reference_fails(self) -> None:
        code, out = self._run("import-intake", "MK-C-NOPE00")
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
