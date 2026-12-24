"""Tests for the P6 final-validation harness helpers (pure functions)."""

from __future__ import annotations

import unittest

from scripts.ops.final_validation import parse_unittest_summary, scan_texts_for_emails


class FinalValidationHelperTests(unittest.TestCase):
    def test_parse_unittest_summary_ok(self):
        out = parse_unittest_summary("....................\nRan 645 tests in 57.7s\n\nOK (skipped=25)\n")
        self.assertEqual(out["ran"], 645)
        self.assertEqual(out["skipped"], 25)
        self.assertEqual(out["status"], "OK")

    def test_parse_unittest_summary_failed(self):
        out = parse_unittest_summary("Ran 12 tests in 1.0s\n\nFAILED (failures=2, skipped=1)\n")
        self.assertEqual(out["ran"], 12)
        self.assertEqual(out["status"], "FAILED")
        self.assertEqual(out["skipped"], 1)
        self.assertEqual(parse_unittest_summary("")["status"], "unknown")

    def test_scan_texts_for_emails_ignores_examples(self):
        texts = [
            "contact: person@example.com and team@example.org",
            "real-looking: jane.doe@gmail.com",
            "duplicate jane.doe@gmail.com",
        ]
        found = scan_texts_for_emails(texts)
        self.assertEqual(found, ["jane.doe@gmail.com"])
        self.assertEqual(scan_texts_for_emails(["nothing here"]), [])


if __name__ == "__main__":
    unittest.main()
