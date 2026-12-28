"""Regression tests for answer-gap diagnosis across driver-specific skip prefixes."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.ops.answer_gap_diagnose import gap_labels, main


def _write_ledger(root: Path, rows: list[dict]) -> None:
    fields = ["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"]
    with (root / "applications.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})


class GapLabelTests(unittest.TestCase):
    def test_required_field_empty_is_counted_and_aggregated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_ledger(root, [
                {"status": "skipped", "reason": "required_field_empty: Location (City)*"},
                {"status": "skipped", "reason": "required_field_empty: Location (City)"},
                {"status": "skipped", "reason": "required_field_empty: LinkedIn Profile*"},
                {"status": "skipped", "reason": "unanswered_required_question: Why us?*"},
                {"status": "skipped", "reason": "company_already_applied"},
                {"status": "submitted", "reason": "ats_submitted"},
            ])
            labels = dict(gap_labels(root))
            self.assertEqual(labels.get("Location (City)"), 2)
            self.assertEqual(labels.get("LinkedIn Profile"), 1)
            self.assertEqual(labels.get("Why us?"), 1)
            self.assertNotIn("company_already_applied", labels)

    def test_custom_modal_fields_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_ledger(root, [{"status": "skipped", "reason": "unanswered_required_question: custom_modal_fields"}])
            self.assertEqual(gap_labels(root), [])

    def test_main_reports_resolved_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "logs").mkdir()
            _write_ledger(root, [
                {"status": "skipped", "reason": "required_field_empty: Email address*"},
                {"status": "skipped", "reason": "required_field_empty: Nonexistent Question XYZ?*"},
            ])
            (root / "answers.json").write_text(json.dumps({"Email address": "candidate@example.com"}), encoding="utf-8")
            (root / "profile.json").write_text(json.dumps({"fullName": "Test Candidate", "email": "candidate@example.com"}), encoding="utf-8")
            rc = main(["--root", str(root)])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
