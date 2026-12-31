"""Discover The Hub (thehub.io) startup jobs and queue them.

Discovery only: The Hub listings link out to the employer's own application page, so
records land in ``queue/portal_thehub.jsonl`` with ``apply_destination =
thehub_job_page`` for the normal handoff / overflow path.

    .venv/bin/python scripts/tools/discover_thehub.py --posted-within 14 --limit 10
    .venv/bin/python scripts/tools/discover_thehub.py --role "AI Engineer" --dry-run
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.common.filelock import locked_path  # noqa: E402
from core.common.target_roles import filter_records, load_target_roles, normalize  # noqa: E402
from core.platforms.thehub.client import fetch_job, search_jobs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", action="append", default=[], help="role phrase to search (repeatable)")
    ap.add_argument("--posted-within", type=int, default=14, help="days; 0 disables the filter")
    ap.add_argument("--limit", type=int, default=10, help="job detail pages to fetch per role")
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
    # The Hub search is loose (it ORs words); a handful of focused queries is enough.
    if len(roles) > 6 and not args.role:
        roles = roles[:6]

    out = ROOT / "queue" / "portal_thehub.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with locked_path(out):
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
                cards = search_jobs(role, limit=max(args.limit * 3, 30), fetch_details=False)
            except Exception as exc:  # noqa: BLE001 - discovery must not crash the run
                print(f"[thehub:{role}] search failed: {str(exc)[:90]}")
                continue
            fetched += len(cards)
            for card in cards:
                seen.setdefault(card["job_id"], card)
            print(f"[thehub:{role}] cards={len(cards)}")

        records = list(seen.values())
        kept = records if args.all_roles else filter_records(records)

        # Listing cards carry no date/description: fetch the detail page only for role-matched jobs.
        detailed: list[dict] = []
        for rec in kept[: max(args.limit * 3, 30)]:
            detail = fetch_job(rec["job_id"])
            if detail:
                detail["company"] = rec.get("company") or detail.get("company", "")
                detail["location"] = rec.get("location") or detail.get("location", "")
                detailed.append(detail)
            else:
                detailed.append(rec)
        kept = detailed

        if args.posted_within:
            from datetime import date, timedelta

            cutoff = (date.today() - timedelta(days=args.posted_within)).isoformat()
            kept = [r for r in kept if not r.get("posted_at") or (r.get("posted_at") or "") >= cutoff]

        # Cross-source dedupe against everything already submitted (normalised company+title).
        submitted_pairs: set[tuple[str, str]] = set()
        ledger = ROOT / "applications.csv"
        if ledger.exists():
            with ledger.open(encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    if (row.get("status") or "") == "submitted":
                        submitted_pairs.add(
                            (normalize(row.get("company") or ""), normalize(row.get("title") or ""))
                        )
        duplicates = [r for r in kept if (normalize(r.get("company", "")), normalize(r.get("title", ""))) in submitted_pairs]
        if duplicates:
            print(f"cross-source dedupe: {len(duplicates)} already submitted elsewhere")
        kept = [r for r in kept if (normalize(r.get("company", "")), normalize(r.get("title", ""))) not in submitted_pairs]

        fresh = [r for r in kept if r["job_id"] not in existing and r["url"] not in existing]
        print(f"\nfunnel: fetched={fetched} unique={len(records)} role-matched={len(kept)} new={len(fresh)}")

        if args.dry_run:
            for r in fresh[:12]:
                print(f"  {r['posted_at']}  {r['title'][:46]:48} {r['company'][:24]:26} {r['location'][:28]}")
            return 0

        with out.open("a", encoding="utf-8") as fh:
            for r in fresh:
                fh.write(
                    json.dumps(
                        {
                            "source": "thehub",
                            "job_id": r["job_id"],
                            "title": r["title"],
                            "company": r.get("company", ""),
                            "location": r.get("location", ""),
                            "posted_at": r.get("posted_at", ""),
                            "url": r["url"],
                            "apply_destination": "thehub_job_page",
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        print(f"queued {len(fresh)} -> {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
