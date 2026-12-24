import json
import unittest
from pathlib import Path

from scripts.tools.discovery_preview import preview


class GuardPreviewTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((Path(__file__).parent / "fixtures/discovery_preview.json").read_text())
        self.data["catalog"] = []
        self.entries = self.data["listings"]

    def test_history_isolation_and_recovery(self):
        for status in (
            "SUBMISSION_PENDING",
            "CONFIRMATION_CHECK",
            "UNKNOWN_RESULT",
            "unknown_result_after_submit",
            "claimed",
        ):
            self.data["histories"] = {"one": [{"company": "Example Inc", "status": status}], "two": []}
            result = preview(self.data)["candidates"]
            self.assertEqual([c["decision"] for c in result["one"]["checks"]], ["review", "review", "unblocked"])
            self.assertEqual([c["decision"] for c in result["two"]["checks"]], ["unblocked"] * 3)

    def test_existing_guard_blocks(self):
        # Submission evidence blocks; failed attempts without submission are retry-eligible.
        for status in ("submitted", "submission_unknown", "needs_review"):
            self.data["histories"] = {"a": [dict(company="Example", status=status, reason="form_not_ready")]}
            result = preview(self.data)["candidates"]["a"]
            self.assertEqual(result["checks"][1]["decision"], "blocked")
            self.assertEqual(result["checks"][1]["baseline"], result["checks"][1]["protected"])
        self.data["histories"] = {"a": [dict(company="Example", status="failed", reason="form_not_ready")]}
        result = preview(self.data)["candidates"]["a"]
        self.assertNotEqual(result["checks"][1]["decision"], "blocked")

    def test_company_alias_by_domain(self):
        self.data["histories"] = {
            "a": [dict(company="Alias", url="https://careers.example.org/foo", status="submitted")]
        }
        self.entries[0]["domain"] = "example.org"
        self.assertEqual(preview(self.data)["candidates"]["a"]["checks"][0]["decision"], "blocked")

    def test_closed_and_unlisted(self):
        self.entries[0]["posting"]["title"] = "Position filled"
        self.entries[1]["posting"]["status"] = "closed"
        self.entries[2]["posting"]["isListed"] = False
        self.entries[3]["posting"]["expired"] = True
        self.assertEqual(preview(self.data)["counts"], {"closed": 4})

    def test_conflicts_hold_both_rows(self):
        for entry in self.entries[:2]:
            entry["domain"] = "example.org"
            entry["posting"]["id"] = 1
        rows = preview(self.data)["rows"]
        self.assertEqual([r["reason"] for r in rows[:2]], ["provider_id_collision"] * 2)
        self.entries[1]["posting"]["id"] = 2
        self.entries[1]["posting"]["hostedUrl"] = "https://example.org/jobs/1"
        self.assertEqual(preview(self.data)["rows"][0]["reason"], "conflicting_url_keys")

    def test_bad_history_fails_closed(self):
        self.data["histories"] = {"a": [{}]}
        with self.assertRaises(ValueError):
            preview(self.data)

    def test_no_workspace_writes(self):
        import subprocess
        import sys
        import tempfile
        import os

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.data["histories"] = {"a": [dict(company="Example", status="submission_unknown")], "b": []}
            (root / "input.json").write_text(json.dumps(self.data))
            for name in ("applications.csv", "profile.json", "queue_state.json", "discovery_queue.jsonl"):
                (root / name).write_text("sentinel")
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            subprocess.check_output(
                [sys.executable, "-B", "-m", "scripts.tools.discovery_preview", "input.json"], cwd=root, env=env
            )
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})
