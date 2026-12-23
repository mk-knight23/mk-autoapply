import json
from pathlib import Path
import unittest

from scripts.tools.evidence_preview import reconcile, row_hash

FIXTURES = Path(__file__).parent / "fixtures"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.ledger = json.loads((FIXTURES / "ledger_projection.json").read_text())
        self.export = json.loads((FIXTURES / "handler_evidence.json").read_text())
        self.events = self.export["events"]
        self.row = self.ledger["applications"][0]

    def test_timeline_replay_and_redaction(self):
        self.events.reverse()
        self.events.append(self.events[0].copy())
        before = json.dumps([self.ledger, self.export])
        result = reconcile(self.ledger, self.export)
        self.assertEqual(result["repeats"], 1)
        self.assertEqual(result["counts"], {"matched": 1, "low_confidence": 1})
        self.assertEqual(result["timeline"][0]["application_ref"], self.events[1]["row_hash"])
        self.assertIsNone(result["timeline"][1]["application_ref"])
        self.assertNotIn(self.row["url"], json.dumps(result))
        self.assertEqual(before, json.dumps([self.ledger, self.export]))

    def test_unknown_never_promoted(self):
        self.row["status"] = "submission_unknown"
        self.events[0]["row_hash"] = row_hash(self.row)
        self.assertEqual(reconcile(self.ledger, self.export)["counts"], {"unconfirmed_submission": 1, "unmatched": 1})

    def test_ambiguous_reference(self):
        self.ledger["applications"].append(self.row)
        self.assertEqual(reconcile(self.ledger, self.export)["counts"], {"ambiguous_reference": 2})

    def test_invalid_evidence(self):
        for patch in (
            {"body": "private"},
            {"candidate": "b" * 32},
            {"confidence": True},
            {"occurred_at": "yesterday"},
            {"kind": "other"},
        ):
            with self.assertRaises(ValueError):
                reconcile(self.ledger, dict(self.export, events=[dict(self.events[0], **patch)]))
        self.events.append(dict(self.events[0], confidence=0.8))
        with self.assertRaises(ValueError):
            reconcile(self.ledger, self.export)
        with self.assertRaises(ValueError):
            reconcile(self.ledger, dict(self.export, schema="unknown"))
