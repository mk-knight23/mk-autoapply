"""Tests for suppressed-exception reporting and CDP port resolution."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common import errors
from core.common.browser import resolve_cdp_port
from scripts.ops import suppressed_report


class TestSuppressedErrors(unittest.TestCase):
    def setUp(self) -> None:
        errors.reset_counts()

    def tearDown(self) -> None:
        errors.reset_counts()

    def test_record_writes_jsonl_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "suppressed.jsonl"
            with patch.dict(os.environ, {"MK_SUPPRESSED_LOG": str(log_path)}):
                errors.record_suppressed("core.common.demo.fill", ValueError("bad field"), detail="Email")
                errors.record_suppressed("core.common.demo.fill", ValueError("second"))
            lines = log_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            first = json.loads(lines[0])
            self.assertEqual(first["scope"], "core.common.demo.fill")
            self.assertEqual(first["error"], "ValueError")
            self.assertEqual(first["message"], "bad field")
            self.assertEqual(first["detail"], "Email")
            self.assertEqual(errors.get_counts()["core.common.demo.fill"], 2)

    def test_record_never_raises_when_log_unwritable(self) -> None:
        with patch.dict(os.environ, {"MK_SUPPRESSED_LOG": "/dev/null/not-a-dir/x.jsonl"}):
            errors.record_suppressed("core.demo.unwritable", RuntimeError("boom"))
        self.assertEqual(errors.get_counts()["core.demo.unwritable"], 1)

    def test_record_throttles_writes_per_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "suppressed.jsonl"
            with patch.dict(os.environ, {"MK_SUPPRESSED_LOG": str(log_path)}):
                for i in range(errors.MAX_ENTRIES_PER_SCOPE + 5):
                    errors.record_suppressed("core.demo.loop", RuntimeError(f"e{i}"))
            lines = log_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), errors.MAX_ENTRIES_PER_SCOPE)
            self.assertEqual(errors.get_counts()["core.demo.loop"], errors.MAX_ENTRIES_PER_SCOPE + 5)

    def test_report_summarises_and_cli_emits_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "suppressed.jsonl"
            with patch.dict(os.environ, {"MK_SUPPRESSED_LOG": str(log_path)}):
                errors.record_suppressed("core.sample.click", TimeoutError("click timed out"))
                errors.record_suppressed("core.sample.click", TimeoutError("click timed out again"))
                errors.record_suppressed("core.sample.fill", ValueError("bad value"))
            report = suppressed_report.summarize(suppressed_report.load_events(log_path))
            self.assertEqual(report["total"], 3)
            self.assertEqual(report["top"][0]["count"], 2)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = suppressed_report.main(["--path", str(log_path), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["total"], 3)
            text = suppressed_report.render_text(report)
            self.assertIn("core.sample.click", text)

    def test_report_missing_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = suppressed_report.summarize(
                suppressed_report.load_events(Path(tmp) / "missing.jsonl")
            )
        self.assertEqual(report["total"], 0)
        self.assertEqual(report["top"], [])


class TestResolveCdpPort(unittest.TestCase):
    def test_default_and_precedence(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_cdp_port(), 9222)
        with patch.dict(os.environ, {"PORT": "8080"}, clear=True):
            self.assertEqual(resolve_cdp_port(), 8080)
        with patch.dict(os.environ, {"PORT": "8080", "MK_CDP_PORT": "9333"}, clear=True):
            self.assertEqual(resolve_cdp_port(), 9333)
        with patch.dict(os.environ, {"MK_CDP_PORT": "not-a-port", "PORT": "70000"}, clear=True):
            self.assertEqual(resolve_cdp_port(), 9222)


if __name__ == "__main__":
    unittest.main()
