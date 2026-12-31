#!/usr/bin/env python3
"""ATS family worker: scout one ATS family's public boards, then apply its queue.

    .venv/bin/python scripts/ops/ats_family_worker.py --family greenhouse --send --target-sent 98
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.orchestration.ats_family import run_family_worker  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--family",
        required=True,
        choices=[
            "greenhouse", "lever", "ashby",
            "workable", "teamtailor", "smartrecruiters",
            "recruitee", "breezy", "bamboohr", "jazzhr", "secondary",
        ],
    )
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--candidate", default="MK-0001")
    ap.add_argument("--target-sent", type=int, default=None)
    ap.add_argument("--send", action="store_true", help="Submit applications (default: dry-run)")
    ap.add_argument("--scrape-max", type=int, default=300)
    ap.add_argument("--idle-sleep", type=float, default=30.0)
    ap.add_argument("--max-cycles", type=int, default=0)
    args = ap.parse_args()
    return run_family_worker(
        family=args.family, config_path=args.config, candidate=args.candidate,
        target_sent=args.target_sent, send=args.send, scrape_max=args.scrape_max,
        idle_sleep=args.idle_sleep, max_cycles=args.max_cycles, root=ROOT,
    )


if __name__ == "__main__":
    raise SystemExit(main())
