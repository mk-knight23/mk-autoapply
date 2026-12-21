"""Review of untrusted resume extraction remains explicit and candidate-scoped."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

from core.candidates.storage import CandidateRegistry
from scripts.web.web_server import AutoApplyWebHandler


def resume_doc(email: str) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:test"><w:p><w:r><w:t>' + email + "</w:t></w:r></w:p></w:document>",
        )
    return data.getvalue()


class ResumeReviewWorkflowTest(unittest.TestCase):
    def test_review_requires_current_extraction_and_is_candidate_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root / "data", repo_root=root)
            first = reg.create_candidate(full_name="Synthetic One")
            second = reg.create_candidate(full_name="Synthetic Two")
            a, b = first["candidate_id"], second["candidate_id"]
            reg.upload_resume_bytes(a, "one.docx", resume_doc("one@example.test"))
            reg.upload_resume_bytes(b, "one.docx", resume_doc("one@example.test"))
            review = reg.get_context(a).load_profile()["lastParsedResume"]
            with self.assertRaises(ValueError):
                reg.update_candidate(a, profile={"lastParsedResume": {"verified": True}})
            with self.assertRaises(ValueError):
                reg.review_resume_extraction(a, expected_digest="wrong", confirmed=True)
            with self.assertRaises(ValueError):
                reg.review_resume_extraction(a, expected_digest=review["reviewDigest"], confirmed=False)
            with self.assertRaises(ValueError):
                reg.review_resume_extraction(b, expected_digest=review["reviewDigest"], confirmed=True)
            reg.review_resume_extraction(a, expected_digest=review["reviewDigest"], confirmed=True)
            self.assertTrue(reg.get_context(a).load_profile()["lastParsedResume"]["verified"])
            self.assertFalse(reg.get_context(b).load_profile()["lastParsedResume"]["verified"])
            self.assertEqual(reg.get_context(a).load_answers(), {})
            reg.upload_resume_bytes(a, "new.docx", resume_doc("new@example.test"))
            self.assertFalse(reg.get_context(a).load_profile()["lastParsedResume"]["verified"])
            with self.assertRaises(ValueError):
                reg.review_resume_extraction(a, expected_digest=review["reviewDigest"], confirmed=True)

    def test_review_endpoint_requires_auth_and_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = CandidateRegistry(data_dir=root / "data", repo_root=root)
            cid = reg.create_candidate(full_name="Synthetic One")["candidate_id"]
            reg.upload_resume_bytes(cid, "one.docx", resume_doc("one@example.test"))
            digest = reg.get_context(cid).load_profile()["lastParsedResume"]["reviewDigest"]

            class Handler(AutoApplyWebHandler):
                data_dir = root / "data"
                admin_token = "synthetic-secret"

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/candidates/{cid}/resume-review"

                def post(body, authenticated):
                    headers = {"Content-Type": "application/json"}
                    if authenticated:
                        headers["Authorization"] = "Bearer synthetic-secret"
                    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
                    try:
                        with urllib.request.urlopen(request) as response:
                            return response.status
                    except urllib.error.HTTPError as error:
                        return error.code

                self.assertEqual(post({"digest": digest, "confirmed": True}, False), 401)
                self.assertEqual(post({"digest": digest}, True), 400)
                self.assertEqual(post({"digest": digest, "confirmed": True}, True), 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
