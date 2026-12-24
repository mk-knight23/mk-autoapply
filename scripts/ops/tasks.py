"""CLI for the durable orchestration task queue.

    .venv/bin/python scripts/ops/tasks.py --db logs/orchestrator/tasks.sqlite stats
    .venv/bin/python scripts/ops/tasks.py --db ... list --status PENDING
    .venv/bin/python scripts/ops/tasks.py --db ... enqueue SUBMIT_APPLICATION --candidate MK-0003 --job-id j1 --platform ats
    .venv/bin/python scripts/ops/tasks.py --db ... reclaim-expired --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.orchestration.task_queue import TaskQueue  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MK AutoApply durable task queue CLI")
    ap.add_argument("--db", default=str(ROOT_DIR / "logs" / "orchestrator" / "tasks.sqlite"))
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("stats")
    p_list = sub.add_parser("list")
    p_list.add_argument("--status")
    p_list.add_argument("--candidate")
    p_list.add_argument("--limit", type=int, default=50)
    p_enq = sub.add_parser("enqueue")
    p_enq.add_argument("task_type")
    p_enq.add_argument("--candidate", default="")
    p_enq.add_argument("--job-id", default="")
    p_enq.add_argument("--platform", default="")
    p_enq.add_argument("--idempotency-key")
    p_enq.add_argument("--priority", type=int, default=0)
    p_reclaim = sub.add_parser("reclaim-expired")
    p_reclaim.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    q = TaskQueue(args.db)
    if args.command == "stats":
        print(json.dumps(q.stats(), indent=2, sort_keys=True))
    elif args.command == "list":
        print(json.dumps(q.list_tasks(status=args.status, candidate_id=args.candidate, limit=args.limit), indent=2, sort_keys=True))
    elif args.command == "enqueue":
        tid = q.enqueue(args.task_type, candidate_id=args.candidate, job_id=args.job_id,
                        platform=args.platform, idempotency_key=args.idempotency_key, priority=args.priority)
        print(json.dumps({"task_id": tid}))
    elif args.command == "reclaim-expired":
        if args.apply:
            print(json.dumps(q.reclaim_expired(), sort_keys=True))
        else:
            print(json.dumps({"dry_run": True, "note": "pass --apply to requeue/flag expired leases"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
