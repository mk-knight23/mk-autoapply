import csv
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from core.common.logger import log_application
from core.candidates.scheduler import _count_verified_window_submissions

class ApplicationTimestampSafetyTests(unittest.TestCase):
    def test_logged_submission_is_aware_and_countable(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / 'applications.csv'
            log_application('ats', 'synthetic', 'Engineer', 'Example', 'https://example.com', 'submitted', csv_path=str(ledger))
            with ledger.open(newline='', encoding='utf-8') as handle:
                row = next(csv.DictReader(handle))
            timestamp = datetime.fromisoformat(row['timestamp'])
            self.assertIsNotNone(timestamp.utcoffset())
            self.assertEqual(_count_verified_window_submissions(ledger, timestamp), (1, 1))

    def test_throttle_counts_new_and_legacy_rows(self):
        from core.common.throttle import _count_submissions
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / 'applications.csv'
            log_application('ats', 'synthetic', 'Engineer', 'Example', 'https://example.com', 'submitted', csv_path=str(ledger))
            with ledger.open('a', newline='', encoding='utf-8') as handle:
                csv.writer(handle).writerow([datetime.now().isoformat(timespec='seconds'), 'ats', 'legacy', '', '', '', 'submitted', '', ''])
            self.assertEqual(_count_submissions(str(ledger)), (2, 2))
