"""Throughput delay, hourly/daily cap enforcement, and STOP kill-switch checking."""

from __future__ import annotations

import csv
import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from core.common.pause import is_paused, marker_active


def _count_submissions(
    csv_path: str,
    platform: str | None = None,
) -> tuple[int, int]:
    """Return (today_count, last_hour_count) of submitted rows in applications.csv."""
    target = Path(csv_path)
    if not target.exists():
        return 0, 0

    today_prefix = date.today().isoformat()
    one_hour_ago = datetime.now() - timedelta(hours=1)
    today_count = 0
    hour_count = 0

    with target.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if platform and row.get("platform") != platform:
                continue
            status = (row.get("status") or "").strip()
            if status != "submitted":
                continue
            ts = (row.get("timestamp") or "").strip()
            if ts.startswith(today_prefix):
                today_count += 1
            try:
                parsed = datetime.fromisoformat(ts)
                cutoff = one_hour_ago.astimezone() if parsed.tzinfo is not None else one_hour_ago
                if parsed >= cutoff:
                    hour_count += 1
            except ValueError:
                pass
    return today_count, hour_count


class Throttle:
    """Enforce configurable delay jitter, daily/hourly caps, and STOP file check."""

    def __init__(
        self,
        min_delay_sec: float = 1.0,
        max_per_day: int = 1000,
        csv_path: str = "applications.csv",
        jitter_pct: float = 0.25,
        max_per_hour: int | None = None,
        platform: str | None = None,
        stop_file: str = "STOP",
        pause_file: str = "PAUSE",
    ) -> None:
        self.min_delay_sec = max(0.0, float(min_delay_sec))
        self.jitter_pct = max(0.0, min(0.9, float(jitter_pct)))
        self.max_per_day = max(0, int(max_per_day))
        self.max_per_hour = int(max_per_hour) if max_per_hour is not None else None
        self.csv_path = csv_path
        self.platform = platform
        self.stop_file = stop_file
        self.pause_file = pause_file
        self._today_count, self._hour_count = _count_submissions(csv_path, platform=platform)

    @property
    def today_count(self) -> int:
        """Number of submitted applications counted for today."""
        return self._today_count

    @property
    def hour_count(self) -> int:
        """Number of submitted applications counted in the last hour."""
        return self._hour_count

    def wait(self) -> float:
        """Pause while a PAUSE sentinel exists, then sleep the configured delay.

        PAUSE is the resumable sibling of STOP: creating the file holds every runner at
        its next job boundary, removing it resumes the same batch where it left off. The
        check lives here because every driver already calls wait() between jobs.
        """
        paused = self.wait_if_paused()
        if self.min_delay_sec <= 0:
            return paused
        factor = 1.0 + random.uniform(-self.jitter_pct, self.jitter_pct)
        delay = max(0.1, self.min_delay_sec * factor)
        time.sleep(delay)
        return delay + paused

    def wait_if_paused(self, poll_sec: float = 2.0, max_wait_sec: float | None = None) -> float:
        """Block while the PAUSE file exists; return seconds spent paused."""
        pf = Path(self.pause_file)
        if not pf.exists():
            return 0.0
        started = time.time()
        while pf.exists():
            if Path(self.stop_file).exists():
                break
            if max_wait_sec is not None and (time.time() - started) >= max_wait_sec:
                break
            time.sleep(poll_sec)
        return time.time() - started

    def can_apply(self) -> bool:
        """Return True if STOP file is absent and daily/hourly caps have not been reached."""
        if is_paused() or is_paused(self.stop_file) or marker_active(Path(self.pause_file)):
            return False
        # 0 = unlimited (no daily/hourly cap).
        if self.max_per_day > 0 and self._today_count >= self.max_per_day:
            return False
        if self.max_per_hour is not None and self.max_per_hour > 0 and self._hour_count >= self.max_per_hour:
            return False
        return True

    def record_apply(self) -> None:
        """Increment in-memory counts of today's and this hour's submitted applications."""
        self._today_count += 1
        self._hour_count += 1
