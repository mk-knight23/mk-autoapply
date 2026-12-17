"""Print daily application velocity and conversion summary from applications.csv."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.metrics import compute_operational_metrics
from core.platforms.ats.overflow import classify_ats


def build_summary(csv_path: str = "applications.csv", target_date: str | None = None, detailed: bool = False) -> str:
    """Aggregate today's (or target_date's) application counts, conversion rates, and skip/fail reasons."""
    day = target_date or date.today().isoformat()
    path = Path(csv_path)
    if not path.exists():
        return f"=== MK AUTO APPLY — DAILY SUMMARY ===\nDate: {day}\nNo applications.csv found."

    by_platform: dict[str, Counter[str]] = defaultdict(Counter)
    by_ats: dict[str, Counter[str]] = defaultdict(Counter)
    skip_reasons: Counter[str] = Counter()
    fail_reasons: Counter[str] = Counter()

    with path.open("r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            ts = (row.get("timestamp") or "").strip()
            if not ts.startswith(day):
                continue
            platform = (row.get("platform") or "unknown").strip()
            status = (row.get("status") or "unknown").strip()
            by_platform[platform][status] += 1
            if platform == "ats":
                ats_kind = classify_ats(row.get("url") or "")
                by_ats[ats_kind][status] += 1
            reason = (row.get("reason") or "unspecified").split(":")[0].strip()
            if status == "skipped":
                skip_reasons[reason] += 1
            elif status in {"failed", "blocked", "submission_unknown", "needs_review"}:
                fail_reasons[reason] += 1

    lines = [
        "=== MK AUTO APPLY — DAILY SUMMARY ===",
        f"Date: {day}",
    ]
    total_submitted = 0
    for plat, counts in sorted(by_platform.items()):
        sub = counts["submitted"]
        total_submitted += sub
        unk = counts["submission_unknown"] + counts["needs_review"]
        attempted = sub + counts["skipped"] + counts["failed"] + counts.get("blocked", 0) + unk
        conv = f" | conv={round((sub / attempted) * 100, 1)}%" if (detailed and attempted > 0) else ""
        unk_str = f", {unk} unknown" if unk else ""
        lines.append(
            f"{plat.capitalize()}: {sub} submitted, {counts['skipped']} skipped, "
            f"{counts['failed']} failed, {counts['dry_run']} dry_run{unk_str}{conv}"
        )
    lines.append(f"Total submitted: {total_submitted}")
    if skip_reasons:
        lines.append("Top skip reasons:")
        for reason, cnt in skip_reasons.most_common(5):
            lines.append(f"  {reason}: {cnt}")
    if detailed and fail_reasons:
        lines.append("Top fail/block reasons:")
        for reason, cnt in fail_reasons.most_common(5):
            lines.append(f"  {reason}: {cnt}")
    if detailed and by_ats:
        lines.append("ATS provider breakdown:")
        for ats_name, counts in sorted(by_ats.items()):
            lines.append(
                f"  {ats_name}: {counts['submitted']} submitted, {counts['skipped']} skipped, "
                f"{counts['failed']} failed, {counts['dry_run']} dry_run"
            )
    overflow = Path("queue/ats_overflow.jsonl")
    if overflow.exists():
        ats_counts: Counter[str] = Counter()
        for line in overflow.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    ats_counts[str(json.loads(line).get("ats") or "other")] += 1
                except json.JSONDecodeError:
                    pass
        if ats_counts:
            summary_str = ", ".join(f"{k}={v}" for k, v in sorted(ats_counts.items()))
            lines.append(f"ATS overflow queued: {sum(ats_counts.values())} ({summary_str})")
    return "\n".join(lines)


def main() -> int:
    """CLI entry point for daily CSV velocity summary."""
    parser = argparse.ArgumentParser(description="Summarize applications.csv velocity.")
    parser.add_argument("--csv", default="applications.csv", help="Path to applications.csv")
    parser.add_argument("--date", default=None, help="Filter YYYY-MM-DD (default: today)")
    parser.add_argument("--detailed", action="store_true", help="Include conversion rate, failure reasons, and ATS provider breakdown")
    parser.add_argument("--metrics", action="store_true", help="Print JSON operational metrics from ledger, queues, and event logs")
    args = parser.parse_args()
    if args.metrics:
        print(json.dumps(compute_operational_metrics(csv_path=args.csv), indent=2))
        return 0
    print(build_summary(csv_path=args.csv, target_date=args.date, detailed=args.detailed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
