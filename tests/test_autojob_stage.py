import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.tools.autojob_preview import classify
from scripts.tools.autojob_stage import local_summary

ROOT = Path(__file__).resolve().parents[1]
TIME = "2026-12-21T12:00:00Z"


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "tests/fixtures/autojob_api.json").read_text())
        self.data["observed_at"] = TIME
        self.job = self.data["jobs"][0]

    def test_real_field_names_and_coverage(self):
        self.data["total"] = 20
        report = classify(self.data, "all")
        self.assertTrue(report["snapshot"]["partial"])
        self.assertEqual(report["source_coverage"]["demo-board"], {"eligible_for_rehearsal": 1, "manual_review": 1})
        row = report["rows"][0]
        self.assertEqual((row["age_days"], row["requisition_id"], row["ai_evidence"]), (2, "234", "jd_text"))
        self.assertNotIn("?ref", row["url"])

    def test_activity_and_deadline(self):
        for field, value, route in [
            ("applied_at", TIME, "manual_review"),
            ("deadline", TIME, "closed"),
            ("deadline", "bad", "manual_review"),
        ]:
            self.job[field] = value
            self.assertEqual(classify(self.data, "all")["rows"][0]["route"], route)
            del self.job[field]

    def test_stage_replay_isolation_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "input.json"
            self.job["research_notes"] = "private-test"
            env = dict(os.environ, HOME=tmp, MK_DATA_DIR=str(root / "real"), PYTHONPATH=str(ROOT))

            def call(alias, review=None):
                path.write_text(json.dumps(self.data))
                return subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "scripts.tools.autojob_preview",
                        str(path),
                        "--stage",
                        alias,
                        "--review-id",
                        review or classify(self.data, "all")["review_id"],
                        "--rehearse",
                        "0",
                    ],
                    env=env,
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                )

            self.assertEqual(call("one", "stale").returncode, 2)
            for alias, count in [("one", 1), ("one", 0), ("two", 1)]:
                result = call(alias)
                self.assertEqual(result.returncode, 0, result.stderr)
                saved = json.loads(result.stdout)["stage"]
                self.assertEqual(saved["added"], count)
                raw = Path(saved["path"]).read_text()
                for secret in ("private-test", "Develop AI tools", "synthetic-fingerprint"):
                    self.assertNotIn(secret, raw)
            self.job["url"] = "https://boards.greenhouse.io/example/jobs/999"
            self.assertEqual(call("one").returncode, 2)
            self.assertEqual(call("../bad").returncode, 2)
            self.assertFalse((root / "real").exists())

    @patch("scripts.tools.autojob_stage.http.client.HTTPConnection")
    def test_optional_ollama(self, client):
        connection = client.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"response":"Review Python requirements"}'
        self.assertEqual(local_summary("model", "listing"), "Review Python requirements")
        client.assert_called_once_with("127.0.0.1", 11434, timeout=10)
        connection.request.side_effect = OSError()
        self.assertIsNone(local_summary("model", "listing"))
