"""Fetch international remote AI/Software job URLs from Remotive, Himalayas & Arbeitnow into queue/browser.jsonl and ats_overflow.jsonl."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

from curl_cffi import requests as curl_requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.logger import get_logger
from core.platforms.ats.overflow import classify_ats, record_overflow_url

logger = get_logger(__name__)

KEYWORDS = ("ai", "llm", "agent", "python", "full stack", "full-stack", "software", "backend", "automation", "solutions engineer", "support engineer")

ROUTABLE_ATS = frozenset({"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters", "jazzhr"})

_DIRECT_ATS_HREF_RE = re.compile(
    r"https?://(?:boards(?:-api)?\.greenhouse\.io|job-boards(?:\.eu)?\.greenhouse\.io|jobs\.lever\.co|"
    r"jobs\.ashbyhq\.com|apply\.workable\.com|[a-z0-9-]+\.recruitee\.com|[a-z0-9-]+\.teamtailor\.com|"
    r"jobs\.smartrecruiters\.com|app\.jazz\.co)/[^\s\"'<>)]+",
    re.I,
)


def _matches_keywords(title: str) -> bool:
    lowered = title.lower()
    return any(kw in lowered for kw in KEYWORDS)


def resolve_ats_destination(url: str, timeout: int = 8) -> str:
    """Resolve remote-board wrapper links (/l/, /apply, HTML apply anchors) to their final ATS URL."""
    raw = str(url or "").strip()
    if not raw or classify_ats(raw) in ROUTABLE_ATS:
        return raw
    try:
        resp = curl_requests.get(raw, impersonate="chrome124", timeout=timeout, allow_redirects=True)
        final_url = str(getattr(resp, "url", "") or raw).strip()
        if classify_ats(final_url) in ROUTABLE_ATS:
            return final_url
        body = str(getattr(resp, "text", "") or "")
        match = _DIRECT_ATS_HREF_RE.search(body)
        if match:
            return match.group(0).rstrip(".,;\"'")
        m_apply = re.search(r'<a[^>]+href=["\']([^"\']+/apply[^"\']*)["\']', body, re.I)
        if m_apply:
            hop = urljoin(final_url, m_apply.group(1))
            r2 = curl_requests.get(hop, impersonate="chrome124", timeout=timeout, allow_redirects=True)
            hop_final = str(getattr(r2, "url", "") or hop).strip()
            if classify_ats(hop_final) in ROUTABLE_ATS:
                return hop_final
    except Exception:
        return raw
    return raw


def fetch_arbeitnow(limit: int = 80, pages: int = 4) -> list[dict[str, str]]:
    """Fetch remote engineering/AI roles from Arbeitnow's public JSON API."""
    out: list[dict[str, str]] = []
    for page in range(1, max(1, pages) + 1):
        resp = curl_requests.get(
            f"https://www.arbeitnow.com/api/job-board-api?page={page}",
            impersonate="chrome124",
            timeout=20,
        )
        resp.raise_for_status()
        jobs = (resp.json() or {}).get("data") or []
        if not jobs:
            break
        for job in jobs:
            title = str(job.get("title") or "")
            url = str(job.get("url") or "").strip()
            if not url or not _matches_keywords(title):
                continue
            remote_flag = bool(job.get("remote"))
            loc = str(job.get("location") or ("Remote" if remote_flag else "")).strip() or "Remote"
            out.append(
                {
                    "platform": "arbeitnow",
                    "id": str(job.get("slug") or url),
                    "title": title,
                    "company": str(job.get("company_name") or ""),
                    "location": loc,
                    "url": url,
                }
            )
            if len(out) >= limit:
                return out
    return out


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
    resolve_ats: bool = True,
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
    for name, fn in (("remotive", fetch_remotive), ("himalayas", fetch_himalayas), ("arbeitnow", fetch_arbeitnow)):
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
            resolved_url = resolve_ats_destination(url) if resolve_ats else url
            ats_kind = classify_ats(resolved_url)
            if ats_kind in ROUTABLE_ATS:
                record_overflow_url(
                    source=item.get("platform", "remote_board"),
                    title=item.get("title", ""),
                    company=item.get("company", ""),
                    url=resolved_url,
                    queue_path=ats_queue,
                )
            item_out = {**item, "url": resolved_url}
            if resolved_url in seen_urls:
                continue
            seen_urls.add(resolved_url)
            handle.write(json.dumps(item_out, ensure_ascii=False) + "\n")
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
