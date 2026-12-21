"""Scheduler quota window regressions using synthetic application records."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from core.candidates.scheduler import _count_window_submissions


class SchedulerWindowSafetyTests(unittest.TestCase):
    def test_seven_day_window_excludes_old_and_future_submissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'applications.csv'
            path.write_text('timestamp,status\n2026-12-11T10:00:00,submitted\n2026-12-12T10:00:00,submitted\n2026-12-18T10:00:00,submitted\n2026-12-19T10:00:00,submitted\n', encoding='utf-8')
            self.assertEqual(_count_window_submissions(path, datetime(2026, 12, 18, 12, tzinfo=timezone.utc)), (1, 2))
