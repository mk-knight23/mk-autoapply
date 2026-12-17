"""Summarise exceptions recorded by core.common.errors.record_suppressed.

Silent ``except ...: pass`` handlers no longer disappear: each one appends a
JSON line to ``logs/suppressed.jsonl``. This command groups those events by
code path and exception type so a run that "looked green" still shows what it
swallowed.

    python scripts/ops/suppressed_report.py
    python scripts/ops/suppressed_report.py --since-hours 24 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def load_events(path: Path, since_hours: float | None = None) -> list[dict]:
    """Read suppressed-exception JSONL records, optionally limited to recent hours."""
    if not path.exists():
        return []
    cutoff = None
    if since_hours is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=since_hours)
    events: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if cutoff and isinstance(event.get("timestamp"), str):
                try:
                    when = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
                except ValueError:
                    when = None
                if when is not None and when < cutoff:
                    continue
            events.append(event)
    return events


def summarize(events: list[dict], top: int = 20) -> dict:
    """Aggregate events by scope, error type, and combined pair."""
    by_scope: Counter[str] = Counter()
    by_error: Counter[str] = Counter()
    by_pair: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for event in events:
        scope = str(event.get("scope") or "<unknown>")
        error = str(event.get("error") or "Unknown")
        by_scope[scope] += 1
        by_error[error] += 1
        pair = f"{scope} :: {error}"
        by_pair[pair] += 1
        if pair not in examples and event.get("message"):
            examples[pair] = str(event["message"])[:160]
    return {
        "total": len(events),
        "by_scope": dict(by_scope.most_common(top)),
        "by_error": dict(by_error.most_common(top)),
        "top": [
            {"scope_error": pair, "count": count, "example": examples.get(pair, "")}
            for pair, count in by_pair.most_common(top)
        ],
    }


def render_text(report: dict) -> str:
    """Render a human-readable summary table."""
    lines = [f"Suppressed exceptions: {report['total']}"]
    if not report["top"]:
        lines.append("  (none recorded)")
        return "\n".join(lines)
    lines.append("")
    lines.append(f"{'Count':>6}  Scope :: Error")
    for row in report["top"]:
        lines.append(f"{row['count']:>6}  {row['scope_error']}")
        if row.get("example"):
            lines.append(f"        └─ {row['example']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Summarise suppressed-exception records.")
    parser.add_argument("--path", default="logs/suppressed.jsonl", help="JSONL file to read")
    parser.add_argument("--since-hours", type=float, default=None, help="Only events this recent")
    parser.add_argument("--top", type=int, default=20, help="Rows to show (default 20)")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of a table")
    args = parser.parse_args(argv)

    path = Path(args.path)
    if not path.is_absolute():
        path = ROOT_DIR / path
    report = summarize(load_events(path, args.since_hours), top=args.top)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
