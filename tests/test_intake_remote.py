"""Tests for scripts/ops/intake_remote.py (production registration fetch)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parents[1]
PDF = b"%PDF-1.4\nproduction resume bytes\n%%EOF\n"
REF = "MK-C-AB12CD"
TOKEN = "test-operator-token"


class _Handler(BaseHTTPRequestHandler):
    calls: list[dict] = []

    def log_message(self, *args):  # noqa: D401
        pass

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        auth = self.headers.get("Authorization", "")
        type(self).calls.append({"path": url.path, "query": parse_qs(url.query), "auth": auth})
        if url.path == "/blob/resume.pdf":
            if not url.query:
                self._json(403, {"error": "missing signature"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(PDF)))
            self.end_headers()
            self.wfile.write(PDF)
            return
        if url.path != "/api/operator":
            self._json(404, {"ok": False})
            return
        if auth != f"Bearer {TOKEN}":
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        action = parse_qs(url.query).get("action", [""])[0]
        if action == "list":
            self._json(200, {"ok": True, "items": [
                {"reference": REF, "status": "ready_for_import", "full_name": "Asha Demo", "created_at": "2026-12-28T10:00:00Z"},
                {"reference": "MK-C-ZZZZZZ", "status": "new", "full_name": "Other", "created_at": "2026-12-28T09:00:00Z"},
            ]})
            return
        if action == "item":
            self._json(200, {"ok": True, "item": _item()})
            return
        if action == "resume":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/blob/resume.pdf?sig=abc")
            self.end_headers()
            return
        self._json(400, {"ok": False})

    def do_POST(self):  # noqa: N802
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls.append({"path": url.path, "body": body, "auth": self.headers.get("Authorization", "")})
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._json(401, {"ok": False})
            return
        if body.get("action") == "imported":
            self._json(200, {"ok": True, "item": {"reference": body.get("reference"), "status": "imported", "import": {"candidate_id": body.get("candidate_id")}}})
            return
        self._json(400, {"ok": False})


def _item() -> dict:
    return {
        "reference": REF,
        "status": "ready_for_import",
        "created_at": "2026-12-28T10:00:00Z",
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
        "linkedin": "",
        "github": "",
        "portfolio": "",
        "consent": {"granted": True, "version": "privacy-2026-12-28", "at": "2026-12-28T10:00:00Z"},
        "resume": {"filename": "asha.pdf", "ext": "pdf", "bytes": len(PDF), "content_type": "application/pdf"},
        "email_confirmation": {"status": "pending"},
        "import": {"state": "not_imported"},
    }


class IntakeRemoteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.api = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        _Handler.calls.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.token_file = Path(self.tmp.name) / "token.txt"
        self.token_file.write_text(TOKEN + "\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, *args: str) -> tuple[int, str, str]:
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "ops" / "intake_remote.py"), *args, "--api", self.api, "--token-file", str(self.token_file)],
            capture_output=True, text=True, timeout=60, cwd=str(REPO),
        )
        return proc.returncode, proc.stdout, proc.stderr

    def test_list_shows_registrations(self) -> None:
        code, out, _err = self._run("list")
        self.assertEqual(code, 0)
        self.assertIn(REF, out)
        self.assertIn("ready_for_import", out)

    def test_fetch_stages_record_and_resume_without_leaking_token(self) -> None:
        out_dir = Path(self.tmp.name) / "fetch"
        code, out, err = self._run("fetch", REF, "--out", str(out_dir))
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertTrue(result["ok"])
        self.assertEqual(result["resume_bytes"], len(PDF))

        folder = out_dir / REF
        record = json.loads((folder / "record.json").read_text())
        self.assertEqual(record["reference"], REF)
        self.assertEqual(record["full_name"], "Asha Demo")
        self.assertEqual(record["consent"], True)
        self.assertEqual(record["consent_version"], "privacy-2026-12-28")
        self.assertEqual(Path(record["resume_path"]).read_bytes(), PDF)
        self.assertEqual(oct((folder / "record.json").stat().st_mode)[-3:], "600")
        self.assertEqual(oct((folder / "resume.pdf").stat().st_mode)[-3:], "600")

        blob_calls = [c for c in _Handler.calls if c["path"] == "/blob/resume.pdf"]
        self.assertTrue(blob_calls, "the signed URL was fetched")
        self.assertEqual(blob_calls[0]["auth"], "", "operator token must not be sent to the storage host")

    def test_mark_imported_posts_candidate_id(self) -> None:
        code, out, err = self._run("mark", REF, "--candidate", "MK-0004")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "imported")
        posts = [c for c in _Handler.calls if "body" in c]
        self.assertEqual(posts[0]["body"]["action"], "imported")
        self.assertEqual(posts[0]["body"]["candidate_id"], "MK-0004")
        self.assertEqual(posts[0]["auth"], f"Bearer {TOKEN}")

    def test_bad_token_is_reported(self) -> None:
        self.token_file.write_text("wrong-token\n")
        code, _out, _err = self._run("list")
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
