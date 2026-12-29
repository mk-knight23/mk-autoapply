import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.common.logger import CSV_HEADERS, log_application
from core.version import __version__


class LedgerVersionTest(unittest.TestCase):
    def test_ranges_and_metadata_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch("core.common.rate_limits.observe_result"):
            ledger = Path(tmp) / "applications.csv"
            meta = ledger.with_suffix(".csv.versions.jsonl")
            for key in ("a", "b"):
                log_application("ats", key, "café", "test", "", "submitted", csv_path=str(ledger))
            a, b = map(json.loads, meta.read_text().splitlines())
            self.assertEqual((a["offset"], a["end"], b["end"]), (0, b["offset"], ledger.stat().st_size))
            self.assertEqual(b["version"], __version__)
            meta.rename(meta.with_suffix(".bak"))
            meta.mkdir()
            with self.assertLogs("core.common.logger", level="WARNING"):
                log_application("ats", "c", "", "", "", "submitted", csv_path=str(ledger))
            with ledger.open() as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(reader.fieldnames, CSV_HEADERS)
                self.assertEqual([row["job_id"] for row in reader], ["a", "b", "c"])
