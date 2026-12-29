#!/usr/bin/env python3
"""Answer provenance + intent-equivalence report for a candidate workspace (read-only).

Writes a privacy-safe manifest (answer hashes only — never answer text) next to the
runtime logs and prints the intent coverage summary, including how many distinct
recorded questions each missing intent would unlock.

Usage:
    .venv/bin/python scripts/ops/answer_provenance_report.py --root ~/.mk-autoapply-live
    .venv/bin/python scripts/ops/answer_provenance_report.py --root ~/.mk-autoapply-live --json
    .venv/bin/python scripts/ops/answer_provenance_report.py --root ... --write logs/answer_provenance.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.common import answer_provenance as ap  # noqa: E402


def ledger_question_counts(ledger: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    if not ledger.is_file():
        return counts
    with ledger.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            reason = (row.get("reason") or "").strip()
            if "unanswered_required_question:" in reason:
                label = reason.split("unanswered_required_question:", 1)[1].strip()
            elif "greenhouse_validation:" in reason:
                label = reason.split("greenhouse_validation:", 1)[1].strip()
            else:
                continue
            label = label.strip().strip("*").strip()
            if label and label != "custom_modal_fields":
                counts[label] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=str(Path.home() / ".mk-autoapply-live"))
    parser.add_argument("--candidate", default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--write", default=None, help="write the hash-only manifest JSON here")
    parser.add_argument("--top", type=int, default=25)
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser()
    profile_path = root / "profile.json"
    profile_version = ""
    candidate = args.candidate
    if profile_path.is_file():
        try:
            prof = json.loads(profile_path.read_text(encoding="utf-8"))
            candidate = candidate or str(prof.get("candidateId") or "") or None
            profile_version = str(prof.get("version") or prof.get("updatedAt") or "")
        except ValueError:
            pass
    candidate = candidate or root.name

    answers = ap.load_json_map(root / "answers.json")
    unknown = ap.load_json_map(root / "logs" / "unknown_questions.json")
    records = ap.build_manifest(
        answers, candidate_id=candidate, unknown=unknown, profile_version=profile_version
    )
    summary = ap.manifest_summary(records, candidate_id=candidate)

    # Ledger-weighted unlock estimate: how many historical skip occurrences sit in
    # intents that currently have no approved answer.
    ledger = ledger_question_counts(root / "applications.csv")
    intent_occurrences: Counter[str] = Counter()
    intent_questions = 0
    for label, n in ledger.items():
        intent_occurrences[ap.intent_for(label)] += n
        intent_questions += 1
    approved_intents = {d["intent"] for d in summary["by_intent"] if d["has_approved_answer"]}
    gap_intents = [(i, n) for i, n in intent_occurrences.most_common() if i not in approved_intents]
    summary["ledger_gap_intents"] = [
        {"intent": i, "ledger_skip_rows": n, "distinct_labels": sum(1 for label in ledger if ap.intent_for(label) == i)}
        for i, n in gap_intents[: args.top]
    ]

    if args.write:
        out = Path(args.write).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "candidate_id": candidate,
                    "generated_at": summary["generated_at"],
                    "records": [r.as_dict() for r in records],
                    "summary": summary,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"wrote {out} ({len(records)} records, hashes only)")

    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    print(f"candidate {candidate}: {summary['records']} provenance records "
          f"({summary['approved']} approved, {summary['recorded_pending_review']} pending review, {summary['missing']} missing)")
    print("\nIntents without an approved answer (unlock potential):")
    for row in summary["by_intent"]:
        if row["has_approved_answer"]:
            continue
        print(f"  {row['intent']:24s} questions={row['distinct_questions']:3d} "
              f"missing={row['missing_answers']:3d} pending={row['recorded_answers']:3d}")
    print("\nLedger-weighted gap intents:")
    for row in summary["ledger_gap_intents"]:
        print(f"  {row['intent']:24s} rows={row['ledger_skip_rows']:6d} labels={row['distinct_labels']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
