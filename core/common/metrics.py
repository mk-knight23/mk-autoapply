"""Operational metrics computed strictly from real ledger and queue records."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from core.common.milestones import DUPLICATE_REASON_PREFIXES


def _count_jsonl_lines(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip())


def compute_operational_metrics(
    csv_path: str | Path = "applications.csv",
    queue_dir: str | Path = "queue",
    log_dir: str | Path = "logs",
) -> dict[str, Any]:
    """Compute summary counts, duplicate prevention, failure causes, and event durations."""
    ledger = Path(csv_path)
    qdir = Path(queue_dir)
    ldir = Path(log_dir)

    queued_jobs = 0
    if qdir.exists():
        for qfile in sorted(qdir.glob("*.jsonl")):
            queued_jobs += _count_jsonl_lines(qfile)

    status_counts: Counter[str] = Counter()
    duplicates_prevented = 0
    failure_reasons: Counter[str] = Counter()
    total_rows = 0

    if ledger.exists():
        with ledger.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                total_rows += 1
                st = (row.get("status") or "").strip().lower()
                rsn = (row.get("reason") or "").strip()
                rsn_low = rsn.lower()
                status_counts[st] += 1
                if st == "skipped" and any(rsn_low.startswith(p) for p in DUPLICATE_REASON_PREFIXES):
                    duplicates_prevented += 1
                if st in {"failed", "blocked", "submission_unknown", "needs_review"} and rsn:
                    failure_reasons[rsn.split(":")[0].strip()[:80]] += 1

    durations_ms: list[float] = []
    if ldir.exists():
        for ev_file in sorted(ldir.glob("events-*.jsonl")):
            for line in ev_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                raw = line.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                dur = ev.get("duration_ms")
                if isinstance(dur, (int, float)) and dur >= 0:
                    durations_ms.append(float(dur))

    avg_duration_ms = round(sum(durations_ms) / len(durations_ms), 1) if durations_ms else None
    return {
        "total_ledger_rows": total_rows,
        "queued_jobs": queued_jobs,
        "confirmed_applications": status_counts["submitted"],
        "failed_applications": status_counts["failed"],
        "blocked_applications": status_counts["blocked"],
        "unknown_submissions": status_counts["submission_unknown"],
        "needs_review": status_counts["needs_review"],
        "skipped_applications": status_counts["skipped"],
        "dry_run_applications": status_counts["dry_run"],
        "duplicates_prevented": duplicates_prevented,
        "common_failure_reasons": [{"reason": r, "count": c} for r, c in failure_reasons.most_common(10)],
        "avg_processing_duration_ms": avg_duration_ms,
        "timed_events": len(durations_ms),
    }
