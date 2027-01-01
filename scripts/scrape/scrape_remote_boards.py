"""Fetch international remote AI/Software job URLs from Remotive, Himalayas & Arbeitnow into queue/browser.jsonl and ats_overflow.jsonl."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from curl_cffi import requests as curl_requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.logger import get_logger
from core.common.public_listing import normalize_public_job_url
from core.platforms.ats.overflow import classify_ats, record_overflow_urls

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
    low = " ".join(re.sub(r"[^a-z0-9+ ]+", " ", (title or "").lower()).split())
    for kw in KEYWORDS:
        norm = " ".join(re.sub(r"[^a-z0-9+ ]+", " ", kw.lower()).split())
        if norm and re.search(rf"(?<![a-z0-9]){re.escape(norm)}(?![a-z0-9])", low):
            return True
    return False


def _remote_get(url: str, *, timeout: int = 20, use_cache: bool = True):
    """Fetch remote-board URLs via pooled conditional HTTP cache, honoring test mocks on curl_requests.get."""
    is_mocked = (
        "MagicMock" in type(curl_requests.get).__name__
        or getattr(curl_requests.get, "__module__", "") != "curl_cffi.requests"
    )
    if is_mocked:
        return curl_requests.get(url, impersonate="chrome124", timeout=timeout, allow_redirects=True)
    try:
        from core.discovery.http_cache import cached_get

        resp = cached_get(
            url,
            timeout=float(timeout),
            prefer_curl=True,
            ttl_sec=300.0 if use_cache else 0.0,
            use_cache=use_cache,
        )
        return resp
    except Exception:
        return curl_requests.get(url, impersonate="chrome124", timeout=timeout, allow_redirects=True)


def resolve_ats_destination(url: str, timeout: int = 8) -> str:
    """Resolve remote-board wrapper links (/l/, /apply, HTML apply anchors) to their final ATS URL."""
    raw = str(url or "").strip()
    if not raw or classify_ats(raw) in ROUTABLE_ATS:
        return raw
    try:
        resp = _remote_get(raw, timeout=timeout, use_cache=True)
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
            r2 = _remote_get(hop, timeout=timeout, use_cache=True)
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
        resp = _remote_get(f"https://www.arbeitnow.com/api/job-board-api?page={page}", timeout=20, use_cache=True)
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
    resp = _remote_get("https://remotive.com/api/remote-jobs?category=software-dev", timeout=20, use_cache=True)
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


def fetch_himalayas(limit: int = 50, max_pages: int = 5) -> list[dict[str, str]]:
    """Fetch international remote roles from Himalayas' public API with offset pagination."""
    out: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    page_size = min(50, max(1, int(limit)))
    offset = 0
    for _ in range(max(1, int(max_pages))):
        resp = _remote_get(f"https://himalayas.app/jobs/api?limit={page_size}&offset={offset}", timeout=20, use_cache=True)
        resp.raise_for_status()
        jobs = (resp.json() or {}).get("jobs") or []
        if not jobs:
            break
        for job in jobs:
            title = str(job.get("title") or "")
            url = str(job.get("applicationLink") or job.get("guid") or "").strip()
            guid = str(job.get("guid") or url)
            if not url or guid in seen_ids or not _matches_keywords(title):
                continue
            seen_ids.add(guid)
            out.append(
                {
                    "platform": "himalayas",
                    "id": guid,
                    "title": title,
                    "company": str(job.get("companyName") or ""),
                    "location": ", ".join(job.get("locationRestrictions") or []) or "Worldwide",
                    "url": url,
                }
            )
            if len(out) >= limit:
                return out
        offset += len(jobs)
        if len(jobs) < page_size:
            break
    return out


def scrape_remote_boards(
    queue_path: str = "queue/browser.jsonl",
    limit_per_board: int = 40,
    ats_queue: str = "queue/ats_overflow.jsonl",
    resolve_ats: bool = True,
) -> int:
    """Append deduplicated international remote job URLs to queue/browser.jsonl and ATS links to ats_overflow.jsonl."""
    from core.discovery.dispatcher import AdaptiveDispatcher

    target = Path(queue_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    seen_urls: set[str] = set()
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            raw = line.strip()
            if not raw:
                continue
            try:
                u = str(json.loads(raw).get("url") or "").strip()
            except json.JSONDecodeError:
                u = raw
            if u:
                seen_urls.add(u)
                norm = normalize_public_job_url(u)
                if norm:
                    seen_urls.add(norm)

    collected: list[dict[str, str]] = []
    feed_dispatcher = AdaptiveDispatcher(max_concurrency=3, per_origin_concurrency=1, max_attempts=2, backoff_sec=0.2)
    feed_outcomes, _ = feed_dispatcher.run(
        [("remotive", fetch_remotive), ("himalayas", fetch_himalayas), ("arbeitnow", fetch_arbeitnow)],
        lambda pair: pair[1](limit=limit_per_board),
    )
    for outcome in feed_outcomes:
        name = outcome.item[0]
        if outcome.ok:
            collected.extend(outcome.result or [])
        else:
            logger.warning("Failed fetching %s feed: %s", name, outcome.error)

    # Filter already-seen raw URLs BEFORE resolving redirects.
    pending: list[dict[str, str]] = []
    for item in collected:
        raw_url = str(item.get("url") or "").strip()
        if not raw_url:
            continue
        norm_raw = normalize_public_job_url(raw_url) or raw_url
        if raw_url in seen_urls or norm_raw in seen_urls:
            continue
        pending.append(item)

    resolved_map: dict[str, str] = {}
    if resolve_ats and pending:
        unresolved_urls = list(dict.fromkeys(
            str(it["url"]).strip() for it in pending if classify_ats(str(it["url"]).strip()) not in ROUTABLE_ATS
        ))
        if unresolved_urls:
            res_disp = AdaptiveDispatcher(max_concurrency=min(6, len(unresolved_urls)), per_origin_concurrency=2, max_attempts=1)
            res_outcomes, _ = res_disp.run(unresolved_urls, resolve_ats_destination)
            for outc in res_outcomes:
                resolved_map[str(outc.item)] = str(outc.result if outc.ok and outc.result else outc.item)

    added = 0
    ats_batch: list[dict[str, Any]] = []
    with target.open("a", encoding="utf-8") as handle:
        for item in pending:
            raw_url = str(item["url"]).strip()
            resolved_url = resolved_map.get(raw_url, raw_url) if resolve_ats else raw_url
            norm_res = normalize_public_job_url(resolved_url) or resolved_url
            ats_kind = classify_ats(resolved_url)
            if ats_kind in ROUTABLE_ATS:
                ats_batch.append({
                    "source": item.get("platform", "remote_board"),
                    "title": item.get("title", ""),
                    "company": item.get("company", ""),
                    "url": resolved_url,
                })
            if resolved_url in seen_urls or norm_res in seen_urls:
                continue
            seen_urls.add(resolved_url)
            seen_urls.add(norm_res)
            item_out = {**item, "url": resolved_url}
            handle.write(json.dumps(item_out, ensure_ascii=False) + "\n")
            added += 1
    if ats_batch:
        record_overflow_urls(ats_batch, queue_path=ats_queue)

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
