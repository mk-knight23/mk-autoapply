"""Discover Teamtailor jobs from public /jobs.json feeds and queue them.

    .venv/bin/python scripts/scrape/scrape_teamtailor.py --host tibber.teamtailor.com
    .venv/bin/python scripts/scrape/scrape_teamtailor.py            # config seeds + queue hosts
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.common.target_roles import title_matches  # noqa: E402
from core.platforms.ats.overflow import record_overflow_url  # noqa: E402
from core.platforms.teamtailor.client import fetch_jobs  # noqa: E402


def queue_hosts() -> list[str]:
    """Teamtailor hosts already present in the ATS queue."""
    q = ROOT / "queue" / "ats_overflow.jsonl"
    hosts: set[str] = set()
    if q.exists():
        for line in q.read_text(encoding="utf-8").splitlines():
            try:
                u = json.loads(line).get("url", "")
            except json.JSONDecodeError:
                continue
            m = re.search(r"https?://([^/]*teamtailor\.com)", u)
            if m:
                hosts.add(m.group(1))
    return sorted(hosts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", action="append", default=[])
    ap.add_argument("--all-roles", action="store_true")
    args = ap.parse_args()

    cfg: dict[str, Any] = {}
    cpath = ROOT / "config.yaml"
    if cpath.exists():
        try:
            cfg = yaml.safe_load(cpath.read_text(encoding="utf-8")) or {}
        except Exception:
            cfg = {}
    seeds = list(cfg.get("ats_boards", {}).get("teamtailor") or [])
    hosts = list(dict.fromkeys(args.host + seeds + queue_hosts()))

    total, kept, added = 0, 0, 0
    for host in hosts:
        try:
            rows = fetch_jobs(host)
        except Exception as exc:
            print(f"[teamtailor:{host}] failed: {str(exc)[:80]}")
            continue
        total += len(rows)
        for r in rows:
            if not args.all_roles and not title_matches(r["title"]):
                continue
            kept += 1
            if record_overflow_url(source=f"teamtailor:{host}", title=r["title"],
                                   company=r["company"], url=r["url"],
                                   queue_path=str(ROOT / "queue" / "ats_overflow.jsonl"),
                                   posted_at=r.get("posted_at", "")):
                added += 1
    print(f"teamtailor hosts={len(hosts)} fetched={total} role-matched={kept} queued={added}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
