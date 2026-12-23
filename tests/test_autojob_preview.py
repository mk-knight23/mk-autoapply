import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.tools.autojob_preview import classify

ROOT = Path(__file__).resolve().parents[1]


class AutojobPreviewTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "tests/fixtures/autojob_preview.json").read_text())
        self.jobs = self.data["jobs"]

    def route(self, market="all"):
        return [row["route"] for row in classify(self.data, market)["rows"]]

    def test_standalone_ai(self):
        for title in ("ai/ML", "AI-powered", "(Ai)"):
            self.jobs[0]["title"] = title
            self.assertEqual(self.route()[0], "eligible_for_rehearsal")
        for title in ("Paid media", "Email", "OpenAI", "AI2", "mailing"):
            self.jobs[0]["title"] = title
            self.assertEqual(self.route()[0], "not_ai")

    def test_description_and_market(self):
        self.assertEqual(self.route("uae")[:2], ["eligible_for_rehearsal", "market_mismatch"])
        for market in ("uk", "remote"):
            self.assertEqual(self.route(market)[:2], ["market_mismatch", "eligible_for_rehearsal"])
        self.jobs[2]["title"] = "AI research"
        self.assertEqual(self.route("usa")[2], "eligible_for_rehearsal")
        result = classify(self.data, "all")
        self.assertEqual(result["rows"][1]["ai_evidence"], "description")
        self.assertNotIn("Build AI-powered", json.dumps(result))

    def test_exclusions(self):
        self.data["history"] = [{"company": "Example", "status": "CONFIRMATION_CHECK"}]
        self.jobs[1]["closed"] = True
        self.jobs[2]["url"] = "https://jobs.lever.co.example.org/ai/123"
        self.assertEqual(self.route(), ["guard_hold", "closed", "manual_review", "manual_review"])

    def test_previous_autojob_activity_requires_review(self):
        for state in ("applied", "submitted", "apply_queue", "submission_pending", "unknown_result", "unrecognized"):
            self.jobs[0]["status"] = state
            self.assertEqual(self.route()[0], "manual_review")

    def test_catalog_duplicate(self):
        self.data["catalog"] = [{"url": self.jobs[0]["url"] + "?ref=x"}]
        self.assertEqual(self.route()[0], "duplicate")

    def run_cli(self, *selection):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "input.json").write_text(json.dumps(self.data))
            env = dict(os.environ, PYTHONPATH=str(ROOT), MK_DATA_DIR=str(root / "protected"))
            result = subprocess.run(
                [sys.executable, "-B", "-m", "scripts.tools.autojob_preview", "input.json", "--rehearse", *selection],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(list(root.iterdir()), [root / "input.json"])
            return result

    def test_disposable_import_and_replay(self):
        result = self.run_cli("0", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        sandbox = json.loads(result.stdout)["sandbox"]
        self.assertEqual(sandbox["initial"]["queued"], 2)
        self.assertEqual(sandbox["replay"], {"queued": 0, "ats_overflow": 0, "skipped": 2})

    def test_candidate_preferences(self):
        self.data["preferences"] = {"remote_only": True}
        result = self.run_cli("0", "1")
        self.assertEqual(json.loads(result.stdout)["sandbox"]["initial"]["queued"], 1)

    def test_unapproved_and_duplicate_selection(self):
        for selection in (("0", "0"), ("2",), ("3",), ("-1",)):
            self.assertEqual(self.run_cli(*selection).returncode, 2)
        self.jobs[1]["company"] = "Example Inc"
        self.assertIn("single identifiable opening", self.run_cli("0", "1").stderr)
