#!/usr/bin/env python3
"""Diagnose answer coverage for the top answer-gap labels recorded in a ledger.

Read-only: loads the answer bank and profile from a runtime root, runs the shared
resolver on each gap label and reports whether it resolves (never prints answers).

Usage:
    .venv/bin/python scripts/ops/answer_gap_diagnose.py --root ~/.mk-autoapply-live
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.common.answers import load_answers  # noqa: E402
from core.common.form_filler import resolve_field_answer  # noqa: E402


GAP_REASON_PREFIXES = (
    "unanswered_required_question:",
    "required_field_empty:",
    "unanswered_required:",
)
_SKIP_LABELS = {"custom_modal_fields", ""}


def gap_labels(root: Path, limit: int = 40) -> list[tuple[str, int]]:
    """Count unanswered-question labels from any ledger skip reason that carries a label.

    Historically only ``unanswered_required_question:`` was parsed, so campaigns whose
    drivers log ``required_field_empty:<label>`` (Greenhouse/Lever/Ashby direct boards)
    reported "0/0 unresolved" and looked perfectly covered. Every label-carrying
    prefix is read now, and the asterisk on required labels is stripped so the same
    question from different drivers aggregates together.
    """
    import csv

    counter: Counter[str] = Counter()
    ledger = root / "applications.csv"
    if not ledger.is_file():
        return []
    with ledger.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            reason = (row.get("reason") or "").strip()
            if not reason:
                continue
            label = ""
            for prefix in GAP_REASON_PREFIXES:
                if prefix in reason:
                    label = reason.split(prefix, 1)[1].strip()
                    break
            if not label and "greenhouse_validation:" in reason:
                label = reason.split("greenhouse_validation:", 1)[1].strip()
            label = label.strip().strip("*").strip()[:120]
            if label and label not in _SKIP_LABELS:
                counter[label] += 1
    return counter.most_common(limit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(Path.home() / ".mk-autoapply-live"))
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser()
    bank = load_answers(str(root / "answers.json"))
    profile_path = root / "profile.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.is_file() else {}
    unknown = {}
    unknown_path = root / "logs" / "unknown_questions.json"
    if unknown_path.is_file():
        try:
            unknown = json.loads(unknown_path.read_text(encoding="utf-8"))
        except ValueError:
            unknown = {}
    merged = dict(unknown)
    merged.update(bank)

    rows = gap_labels(root, limit=args.limit)
    resolved = unresolved = 0
    for label, count in rows:
        ans = resolve_field_answer(label, merged, profile)
        ok = bool(ans and str(ans).strip())
        resolved += int(ok)
        unresolved += int(not ok)
        print(f"{'OK  ' if ok else 'MISS'} {count:5d}  {label[:90]}")
    print(f"\nresolved {resolved}/{len(rows)}  unresolved {unresolved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
