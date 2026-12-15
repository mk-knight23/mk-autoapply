"""Answer-gap inbox: rank the screening questions that keep blocking applications.

Adapted from OfferOS's answer-gap view (averatec0773/offeros,
``apps/web/src/app/api/v1/answers/gaps/route.ts``) and Morrow's "Action inbox":
every skipped/blank required question from the ledger and every empty entry in
``logs/unknown_questions.json`` is aggregated into one ranked list. Each row says
whether the answer bank can already answer it — so the operator sees a short,
clear-once list instead of hunting through skip reasons.

Usage:
    python scripts/ops/answer_gaps.py                 # markdown report (top 40)
    python scripts/ops/answer_gaps.py --limit 80      # more rows
    python scripts/ops/answer_gaps.py --json          # machine-readable JSON
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.answers import load_answers, lookup, normalize


def _extract_labels(reason: str) -> list[str]:
    """Pull question labels out of a ledger reason string."""
    reason = str(reason or "")
    labels: list[str] = []
    for marker in ("required_field_empty:", "unanswered_required_question:"):
        if marker in reason:
            tail = reason.split(marker, 1)[1].strip()
            for part in tail.split("; "):
                part = part.strip()
                if part and part != "custom_modal_fields":
                    labels.append(part)
            break
    return labels


def build_gaps(
    csv_path: Path | str = "applications.csv",
    unknown_path: Path | str = "logs/unknown_questions.json",
    answers_path: Path | str = "answers.json",
    limit: int = 40,
) -> dict[str, Any]:
    """Aggregate unanswered screening questions, ranked by how often they block."""
    csv_path = Path(csv_path)
    answers: dict[str, str] = {}
    try:
        answers = load_answers(str(answers_path))
    except Exception:
        answers = {}

    gaps: dict[str, dict[str, Any]] = {}

    def _touch(label: str, ts: str = "", source: str = "") -> None:
        norm = normalize(label)
        if not norm:
            return
        g = gaps.get(norm)
        if g is None:
            g = {"question": label.strip(), "count": 0, "first_seen": ts, "last_seen": ts, "sources": set()}
            gaps[norm] = g
        g["count"] += 1
        if ts and (not g["first_seen"] or ts < g["first_seen"]):
            g["first_seen"] = ts
        if ts and ts > (g["last_seen"] or ""):
            g["last_seen"] = ts
        if source:
            g["sources"].add(source)

    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                for label in _extract_labels(row.get("reason") or ""):
                    _touch(label, (row.get("timestamp") or "")[:19], "ledger")

    try:
        unknown = json.loads(Path(unknown_path).read_text(encoding="utf-8"))
        if isinstance(unknown, dict):
            for q, v in unknown.items():
                if not str(v or "").strip():
                    _touch(str(q), "", "unknown_questions")
    except Exception:
        pass

    rows = []
    for g in gaps.values():
        answered = bool(lookup(g["question"], answers)) if answers else False
        rows.append(
            {
                "question": g["question"],
                "count": g["count"],
                "first_seen": g["first_seen"],
                "last_seen": g["last_seen"],
                "answered_now": answered,
                "sources": sorted(g["sources"]),
            }
        )
    rows.sort(key=lambda r: (-r["count"], r["question"].lower()))
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total_blocked_labels": len(rows),
        "open": sum(1 for r in rows if not r["answered_now"]),
        "answerable_now": sum(1 for r in rows if r["answered_now"]),
        "gaps": rows[:limit],
    }


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# Answer-gap inbox",
        "",
        f"Generated {payload['generated_at']} · {payload['total_blocked_labels']} distinct blocking questions · "
        f"{payload['open']} still open · {payload['answerable_now']} answerable from the answer bank",
        "",
        "| # | Question | Attempts | Last seen | Status |",
        "|---:|---|---:|---|---|",
    ]
    for i, g in enumerate(payload["gaps"], 1):
        status = "ANSWERED (bank)" if g["answered_now"] else "OPEN — add to answers.json"
        q = g["question"].replace("|", "\\|")
        if len(q) > 150:
            q = q[:147] + "..."
        lines.append(f"| {i} | {q} | {g['count']} | {g['last_seen'][:16] or '—'} | {status} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Rank unanswered screening questions from the ledger and unknown bank.")
    parser.add_argument("--csv", default="applications.csv")
    parser.add_argument("--unknown", default="logs/unknown_questions.json")
    parser.add_argument("--answers", default="answers.json")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--out", default="logs/answer_gaps.md")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of markdown")
    args = parser.parse_args()

    payload = build_gaps(csv_path=args.csv, unknown_path=args.unknown, answers_path=args.answers, limit=args.limit)
    md = render_markdown(payload)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
