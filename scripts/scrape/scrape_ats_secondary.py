"""Discover jobs on secondary ATS from the slugs already present in the ATS queue.

Seeds come from our own backlog (``queue/ats_overflow.jsonl``), so no company directory is
needed: every SmartRecruiters company, Breezy host and BambooHR host that has already sent
us a link gets its public feed read for *more* roles.

    .venv/bin/python scripts/scrape/scrape_ats_secondary.py
    .venv/bin/python scripts/scrape/scrape_ats_secondary.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.target_roles import title_matches  # noqa: E402
from core.platforms.ats.overflow import record_overflow_url  # noqa: E402
from core.platforms.ats_secondary.client import (  # noqa: E402
    bamboohr_feed, breezy_feed, smartrecruiters_feed,
)


def seeds() -> tuple[set[str], set[str], set[str]]:
    sr: set[str] = set()
    bz: set[str] = set()
    bb: set[str] = set()
    q = ROOT / "queue" / "ats_overflow.jsonl"
    if not q.exists():
        return sr, bz, bb
    for line in q.read_text(encoding="utf-8").splitlines():
        try:
            u = json.loads(line).get("url", "")
        except json.JSONDecodeError:
            continue
        m = re.search(r"jobs\.smartrecruiters\.com/([^/]+)/", u)
        if m:
            sr.add(m.group(1))
        m = re.search(r"https?://([^/]+)\.breezy\.hr", u)
        if m:
            bz.add(m.group(1))
        m = re.search(r"https?://([^/]+)\.bamboohr\.com", u)
        if m:
            bb.add(m.group(1))
    return sr, bz, bb


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    sr, bz, bb = seeds()
    print(f"seeds: smartrecruiters={len(sr)} breezy={len(bz)} bamboohr={len(bb)}")
    feeds = [(smartrecruiters_feed, s) for s in sorted(sr)] + \
            [(breezy_feed, h) for h in sorted(bz)] + [(bamboohr_feed, h) for h in sorted(bb)]

    fetched = kept = added = 0
    for fn, arg in feeds:
        try:
            rows = fn(arg)
        except Exception as exc:
            print(f"  {fn.__name__}({arg}) failed: {str(exc)[:70]}")
            continue
        fetched += len(rows)
        for r in rows:
            if not title_matches(r["title"]):
                continue
            kept += 1
            if args.dry_run:
                continue
            if record_overflow_url(source=f"{r['ats']}:{arg}", title=r["title"], company=r["company"],
                                   url=r["url"], queue_path=str(ROOT / "queue" / "ats_overflow.jsonl"),
                                   posted_at=r.get("posted_at", "")):
                added += 1
    print(f"secondary ATS: fetched={fetched} role-matched={kept} queued={added}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
