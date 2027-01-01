"""Discover HiringCafe jobs through its official MCP endpoint and queue them.

Discovery only: HiringCafe exposes no submission API and its job pages sit behind a
Cloudflare browser check, so records land in ``queue/portal_hiringcafe.jsonl`` with
``apply_destination = hiringcafe_job_page`` for the normal handoff path.

    .venv/bin/python scripts/tools/discover_hiringcafe.py --posted-within 3 --limit 50
    .venv/bin/python scripts/tools/discover_hiringcafe.py --role "AI Engineer"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.common.target_roles import filter_records, load_target_roles, normalize  # noqa: E402
from core.platforms.hiringcafe.client import search_jobs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", action="append", default=[], help="role phrase to search (repeatable)")
    ap.add_argument("--posted-within", type=int, default=3, help="days; 0 disables the filter")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--location", default="remote")
    ap.add_argument("--all-roles", action="store_true", help="skip the target-role filter")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg: dict = {}
    cfg_path = ROOT / "config.yaml"
    if cfg_path.exists():
        try:
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        except Exception:
            cfg = {}
    roles = args.role or load_target_roles(cfg)

    out = ROOT / "queue" / "portal_hiringcafe.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    existing: set[str] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                existing.add(json.loads(line).get("job_id", ""))
            except json.JSONDecodeError:
                continue

    seen: dict[str, dict] = {}
    fetched = 0
    for role in roles:
        try:
            rows = search_jobs(search=role, location=args.location,
                               posted_within_days=args.posted_within or None,
                               limit=args.limit)
        except Exception as exc:
            print(f"[hiringcafe:{role}] search failed: {str(exc)[:90]}")
            continue
        fetched += len(rows)
        for r in rows:
            seen.setdefault(r["job_id"], r)
        print(f"[hiringcafe:{role}] fetched={len(rows)}")

    records = list(seen.values())
    kept = records if args.all_roles else filter_records(records)

    # Cross-source dedupe: the same vacancy discovered elsewhere (Indeed/Glassdoor/ATS)
    # must not become a second application. Compare normalised company + title against
    # everything already submitted.
    submitted_pairs: set[tuple[str, str]] = set()
    ledger = ROOT / "applications.csv"
    if ledger.exists():
        import csv as _csv
        with ledger.open(encoding="utf-8", newline="") as fh:
            for row in _csv.DictReader(fh):
                if (row.get("status") or "") == "submitted":
                    submitted_pairs.add((normalize(row.get("company") or ""),
                                         normalize(row.get("title") or "")))

    duplicates = [r for r in kept
                  if (normalize(r.get("company", "")), normalize(r.get("title", ""))) in submitted_pairs]
    if duplicates:
        print(f"cross-source dedupe: {len(duplicates)} already submitted elsewhere")
    kept = [r for r in kept
            if (normalize(r.get("company", "")), normalize(r.get("title", ""))) not in submitted_pairs]

    fresh = [r for r in kept if r["job_id"] not in existing and r["url"] not in existing]

    print(f"\nfunnel: fetched={fetched} unique={len(records)} role-matched={len(kept)} new={len(fresh)}")
    if args.dry_run:
        for r in fresh[:10]:
            print(f"  {r['posted_at']}  {r['title'][:46]:48} {r['company'][:22]}")
        return 0

    from core.common.filelock import locked_path

    with locked_path(out):
        existing_now: set[str] = set(existing)
        if out.exists():
            for line in out.read_text(encoding="utf-8").splitlines():
                try:
                    existing_now.add(json.loads(line).get("job_id", ""))
                except json.JSONDecodeError:
                    continue
        with out.open("a", encoding="utf-8") as fh:
            for r in fresh:
                if r["job_id"] in existing_now:
                    continue
                rec = {
                    "source": "hiringcafe",
                    "job_id": r["job_id"],
                    "title": r["title"],
                    "company": r.get("company", ""),
                    "location": r.get("location", ""),
                    "workplace": r.get("workplace", ""),
                    "employment_type": r.get("employment_type", ""),
                    "seniority": r.get("seniority", ""),
                    "posted_at": r.get("posted_at", ""),
                    "url": r["url"],
                    "apply_destination": "hiringcafe_job_page",
                }
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                existing_now.add(r["job_id"])
    print(f"queued {len(fresh)} -> {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
