"""Fetch international remote AI/Software job URLs from public Remotive & Himalayas feeds into queue/browser.jsonl."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from curl_cffi import requests as curl_requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.logger import get_logger
from core.platforms.ats.overflow import classify_ats, record_overflow_url

logger = get_logger(__name__)

KEYWORDS = ("ai", "llm", "agent", "python", "full stack", "full-stack", "software", "backend", "automation")


def _matches_keywords(title: str) -> bool:
    lowered = title.lower()
    return any(kw in lowered for kw in KEYWORDS)


def fetch_remotive(limit: int = 50) -> list[dict[str, str]]:
    """Fetch international remote software/AI roles from Remotive's public API."""
    resp = curl_requests.get(
        "https://remotive.com/api/remote-jobs?category=software-dev",
        impersonate="chrome124",
        timeout=20,
    )
    resp.raise_for_status()
    jobs = (resp.json() or {}).get("jobs") or []
    out: list[dict[str, str]] = []
    for job in jobs:
        title = str(job.get("title") or "")
        url = str(job.get("url") or "").strip()
        if not url or not _matches_keywords(title):
            continue
        out.append(
            {
                "platform": "remotive",
                "id": str(job.get("id") or ""),
                "title": title,
                "company": str(job.get("company_name") or ""),
                "location": str(job.get("candidate_required_location") or "Worldwide"),
                "url": url,
            }
        )
        if len(out) >= limit:
            break
    return out


def fetch_himalayas(limit: int = 50) -> list[dict[str, str]]:
    """Fetch international remote roles from Himalayas' public API."""
    resp = curl_requests.get(
        "https://himalayas.app/jobs/api?limit=50",
        impersonate="chrome124",
        timeout=20,
    )
    resp.raise_for_status()
    jobs = (resp.json() or {}).get("jobs") or []
    out: list[dict[str, str]] = []
    for job in jobs:
        title = str(job.get("title") or "")
        url = str(job.get("applicationLink") or job.get("guid") or "").strip()
        if not url or not _matches_keywords(title):
            continue
        out.append(
            {
                "platform": "himalayas",
                "id": str(job.get("guid") or url),
                "title": title,
                "company": str(job.get("companyName") or ""),
                "location": ", ".join(job.get("locationRestrictions") or []) or "Worldwide",
                "url": url,
            }
        )
        if len(out) >= limit:
            break
    return out


def scrape_remote_boards(
    queue_path: str = "queue/browser.jsonl",
    limit_per_board: int = 40,
    ats_queue: str = "queue/ats_overflow.jsonl",
) -> int:
    """Append deduplicated international remote job URLs to queue/browser.jsonl and ATS links to ats_overflow.jsonl."""
    target = Path(queue_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    seen_urls: set[str] = set()
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            raw = line.strip()
            if not raw:
                continue
            try:
                seen_urls.add(str(json.loads(raw).get("url") or "").strip())
            except json.JSONDecodeError:
                seen_urls.add(raw)

    collected: list[dict[str, str]] = []
    for name, fn in (("remotive", fetch_remotive), ("himalayas", fetch_himalayas)):
        try:
            collected.extend(fn(limit=limit_per_board))
        except Exception as exc:
            logger.warning("Failed fetching %s feed: %s", name, exc)

    added = 0
    with target.open("a", encoding="utf-8") as handle:
        for item in collected:
            url = item["url"]
            if not url:
                continue
            ats_kind = classify_ats(url)
            if ats_kind in {"greenhouse", "lever", "ashby", "workable"}:
                record_overflow_url(
                    source=item.get("platform", "remote_board"),
                    title=item.get("title", ""),
                    company=item.get("company", ""),
                    url=url,
                    queue_path=ats_queue,
                )
            if url in seen_urls:
                continue
            seen_urls.add(url)
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            added += 1

    return added


def main() -> int:
    """CLI entry point for scraping global remote boards into queue/browser.jsonl."""
    parser = argparse.ArgumentParser(description="Scrape international remote boards into queue/browser.jsonl.")
    parser.add_argument("--queue", default="queue/browser.jsonl", help="Output browser queue JSONL path")
    parser.add_argument("--ats-queue", default="queue/ats_overflow.jsonl", help="Output ATS overflow queue JSONL path")
    parser.add_argument("--limit", type=int, default=40, help="Max jobs per board")
    args = parser.parse_args()

    added = scrape_remote_boards(queue_path=args.queue, limit_per_board=args.limit, ats_queue=args.ats_queue)
    print(f"Added {added} new international remote jobs to {args.queue}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
