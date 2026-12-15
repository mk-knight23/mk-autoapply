"""Discover Indeed jobs through the GraphQL API and queue them for the submitter.

Fast, structured, and — unlike HTML scraping — every record carries a real posting date
and the canonical job URL. Writes `queue/portal_indeed_<cc>.jsonl`, which
`portal_submit.py --source indeed` consumes.

    .venv/bin/python scripts/tools/discover_indeed.py --country GB --limit 100 --easy-apply
    .venv/bin/python scripts/tools/discover_indeed.py --country US --limit 100 --hours-old 72
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.platforms.indeed import api


def main() -> int:
    args = sys.argv[1:]

    def arg(name: str, default: str | None = None) -> str | None:
        return args[args.index(name) + 1] if name in args else default

    country = (arg("--country", "US") or "US").upper()
    limit = int(arg("--limit", "100") or 100)
    keywords = arg("--keywords", "AI Engineer") or "AI Engineer"
    location = arg("--location", "Remote") or "Remote"
    hours_old = arg("--hours-old")
    easy_apply = "--easy-apply" in args

    jobs = api.search(
        keywords, location, country, limit,
        remote_only=True,
        easy_apply=easy_apply,
        hours_old=int(hours_old) if hours_old else None,
    )
    records = api.to_queue_records(jobs, country)

    # Simple role gate: keep only the selected target roles. No scoring — a title is in
    # or out. Pass --all-roles to discover everything the query returns.
    if "--all-roles" not in args:
        try:
            from core.common.target_roles import filter_records
            before = len(records)
            records = filter_records(records)
            print(f"indeed {country}: role filter kept {len(records)}/{before}")
        except Exception as exc:  # never let the filter break discovery
            print(f"indeed {country}: role filter skipped ({str(exc)[:60]})")

    out = ROOT / "queue" / f"portal_indeed_{country.lower()}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    existing: set[str] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                existing.add(json.loads(line).get("job_id", ""))
            except json.JSONDecodeError:
                continue

    added = 0
    with out.open("a", encoding="utf-8") as fh:
        for rec in records:
            if rec["job_id"] in existing:
                continue
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            existing.add(rec["job_id"])
            added += 1

    print(f"indeed {country}: fetched={len(records)} queued={added} -> {out.name}")

    # Off-Indeed postings carry the employer's own URL: feed them to the ATS queue,
    # which is the highest-response channel and was empty.
    ats_path = ROOT / "queue" / "ats_overflow.jsonl"
    ats_existing: set[str] = set()
    if ats_path.exists():
        for line in ats_path.read_text(encoding="utf-8").splitlines():
            try:
                ats_existing.add(json.loads(line).get("url", ""))
            except json.JSONDecodeError:
                continue
    ats_added = 0
    with ats_path.open("a", encoding="utf-8") as fh:
        for rec in records:
            direct = rec.get("direct_url") or ""
            if not direct or direct in ats_existing:
                continue
            fh.write(json.dumps({
                "platform": "indeed",
                "source": "indeed",
                "country": country.upper(),
                "title": rec.get("title", ""),
                "company": rec.get("company", ""),
                "url": direct,
                "posted_at": rec.get("posted_at", ""),
            }, ensure_ascii=False) + "\n")
            ats_existing.add(direct)
            ats_added += 1
    print(f"  employer/ATS links queued: {ats_added}")

    if records:
        newest = sorted(records, key=lambda r: r.get("posted_at") or "", reverse=True)[:3]
        for r in newest:
            print(f"  {(r.get('posted_at') or '')[:10]}  {r['title'][:52]:54} {r['company'][:26]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
