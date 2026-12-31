"""Tests for website snapshot generation and live CSV query helpers."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from scripts.web.build_web_data import build_overview_payload, query_applications
from scripts.web.web_server import AutoApplyWebHandler


class TestWebShowcaseData(unittest.TestCase):
    def test_build_overview_and_query_with_pii_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "queue").mkdir()
            (root / "logs").mkdir()
            (root / "core" / "common").mkdir(parents=True)
            (root / "core" / "platforms" / "ziprecruiter").mkdir(parents=True)
            (root / "scripts").mkdir()
            (root / "docs").mkdir()
            (root / "extension").mkdir()

            (root / "applications.csv").write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-07T10:00:00,ziprecruiter,1,AI Engineer,Acme AI,https://example.com/1,submitted,,\n"
                "2026-12-07T10:05:00,wellfound,2,ML Engineer,Beta Corp,https://example.com/2,skipped,red_qualification_blocker,\n",
                encoding="utf-8",
            )
            (root / "answers.json").write_text(
                json.dumps(
                    {
                        "Phone Number": "+1 999-555-0199",
                        "Work Email": "secret@example.com",
                        "Contact number": "+1 999-555-0199",
                        "Address Line": "42 Example Street, Springfield 413512",
                        "Open to Remote?": "Yes",
                    }
                ),
                encoding="utf-8",
            )
            (root / "profile.json").write_text(
                '{"fullName": "Jane Doe", "yearsOfExperience": "3", "targetMarkets": ["Remote"]}',
                encoding="utf-8",
            )
            (root / "config.yaml").write_text("throttle:\n  max_per_day: 1000\n", encoding="utf-8")

            payload = build_overview_payload(root)
            self.assertEqual(payload["totals"]["submitted"], 1)
            self.assertEqual(payload["totals"]["skipped"], 1)
            self.assertEqual(payload["totals"]["answersCount"], 5)
            answers_map = {a["question"]: a["answer"] for a in payload["answers"]}
            self.assertIn("[masked]", answers_map["Phone Number"])
            self.assertNotIn("secret@example.com", answers_map["Work Email"])
            self.assertNotIn("555-0199", answers_map["Contact number"])
            self.assertEqual(answers_map["Address Line"], "[address masked]")
            self.assertEqual(answers_map["Open to Remote?"], "Yes")

            q_sub = query_applications(root, status="submitted")
            self.assertEqual(q_sub["total"], 1)
            self.assertEqual(q_sub["rows"][0]["company"], "Acme AI")

            q_search = query_applications(root, q="beta")
            self.assertEqual(q_search["total"], 1)
            self.assertEqual(q_search["rows"][0]["platform"], "wellfound")

    def test_web_server_serves_dist_and_live_api(self) -> None:
        class TestHandler(AutoApplyWebHandler):
            admin_token = "synthetic-test-token"

        server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                # web/dist is a build artifact and is not committed; CI builds it.
                dist_dir = Path(__file__).resolve().parent.parent / "web" / "dist"
                self.assertEqual(health["distExists"], dist_dir.is_dir())

            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/overview", headers={"X-Admin-Token": "synthetic-test-token"}), timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                overview = json.loads(resp.read().decode("utf-8"))
                self.assertIn("totals", overview)
                self.assertGreaterEqual(overview["totals"]["submitted"], 0)

            with urllib.request.urlopen(
                urllib.request.Request(f"http://127.0.0.1:{port}/api/applications?status=submitted&limit=5", headers={"X-Admin-Token": "synthetic-test-token"}), timeout=15
            ) as resp:
                self.assertEqual(resp.status, 200)
                apps = json.loads(resp.read().decode("utf-8"))
                self.assertLessEqual(len(apps["rows"]), 5)
                self.assertTrue(all(r["status"] == "submitted" for r in apps["rows"]))

            if dist_dir.is_dir():
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("MK AutoApply", html)
            else:
                # No build artifact in a fresh clone: the server reports 404 rather than crashing.
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
                self.assertEqual(ctx.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
