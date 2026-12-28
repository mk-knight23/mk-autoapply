#!/usr/bin/env python3
"""Inspect and reconcile durable application reservations (read-only by default).

Usage:
    .venv/bin/python scripts/ops/reservation_admin.py --root ~/.mk-autoapply-live counts
    .venv/bin/python scripts/ops/reservation_admin.py --root ~/.mk-autoapply-live list --state UNKNOWN_PENDING_REVIEW
    .venv/bin/python scripts/ops/reservation_admin.py --root ~/.mk-autoapply-live show --candidate MK-0001 --job ats:123
    .venv/bin/python scripts/ops/reservation_admin.py --root ~/.mk-autoapply-live reconcile \\
        --candidate MK-0001 --job ats:123 --submitted --evidence "employer email 2026-12-27"

Only ``reconcile`` writes, and only to move an ``UNKNOWN_PENDING_REVIEW`` row to
``VERIFIED_SUBMITTED`` or ``FAILED_RECOVERABLE`` with the evidence recorded.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.verification import reservations as rv  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=".", help="runtime root (DB at <root>/logs/application_reservations.sqlite3)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("counts")
    p_list = sub.add_parser("list")
    p_list.add_argument("--state", default=None)
    p_list.add_argument("--limit", type=int, default=50)
    p_show = sub.add_parser("show")
    p_show.add_argument("--candidate", required=True)
    p_show.add_argument("--job", required=True)
    p_rec = sub.add_parser("reconcile")
    p_rec.add_argument("--candidate", required=True)
    p_rec.add_argument("--job", required=True)
    p_rec.add_argument("--submitted", action="store_true", help="evidence proves the submission landed")
    p_rec.add_argument("--evidence", default="")
    args = parser.parse_args(argv)

    path = rv.store_path(args.root)
    if not path.is_file() and args.cmd != "reconcile":
        print(f"no reservation store at {path}")
        return 0
    store = rv.ReservationStore(path)
    if args.cmd == "counts":
        print(json.dumps(store.counts(), indent=2))
    elif args.cmd == "list":
        print(json.dumps(store.list_rows(args.state, args.limit), indent=2, default=str))
    elif args.cmd == "show":
        print(json.dumps({"row": store.get(args.candidate, args.job), "events": store.events(args.candidate, args.job)},
                         indent=2, default=str))
    elif args.cmd == "reconcile":
        row = store.reconcile(args.candidate, args.job, submitted=args.submitted, evidence=args.evidence)
        print(json.dumps(row, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
