"""The Hub (thehub.io) discovery client — Nordic / European startup jobs.

Verified 2026-12-18:
  * ``GET https://thehub.io/jobs?search=<q>`` returns 200 to ``curl_cffi`` with Chrome
    impersonation (the search parameter is ``search``; ``query`` is ignored);
  * the listing page carries job cards with the title in
    ``card-job-find-list__position`` (plus company / location spans) and the job id in
    ``<a href="/jobs/<24-hex>">``;
  * every job page embeds a schema.org ``JobPosting`` JSON-LD block
    (``<script data-hid="ldjson-schema" type="application/ld+json">``) with title,
    datePosted, hiringOrganization.name, jobLocation and description.

Discovery only: nothing here submits. The Hub listings usually link out to the
employer's own application (or an ATS) — the job page URL is recorded so the normal
handoff/overflow path can resolve the destination.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from typing import Any
from urllib.parse import quote_plus

from curl_cffi import requests as cr

BASE_URL = "https://thehub.io"
_LDJSON_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I
)
_TAG_RE = re.compile(r"<[^>]+>")
_CARD_RE = re.compile(
    r'card-job-find-list__position">(?P<title>[^<]+)</span>'
    r'(?P<rest>.*?)<a href="/jobs/(?P<id>[0-9a-f]{24})"',
    re.S,
)
_SPAN_RE = re.compile(r"<span>([^<]*)</span>")
_JOB_ID_RE = re.compile(r'/jobs/([0-9a-f]{24})')


def _get(url: str, timeout: int = 30) -> str:
    resp = cr.get(url, impersonate="chrome124", timeout=timeout)
    resp.raise_for_status()
    return resp.text or ""


def job_ids_from_listing(html_text: str) -> list[str]:
    """Return unique job ids in page order from a listing/search page."""
    return list(dict.fromkeys(_JOB_ID_RE.findall(html_text or "")))


def parse_listing_cards(html_text: str) -> list[dict[str, str]]:
    """Parse job cards (title, company, location, id) from a The Hub listing page."""
    cards: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in _CARD_RE.finditer(html_text or ""):
        jid = m.group("id")
        if jid in seen:
            continue
        seen.add(jid)
        title = html_lib.unescape(m.group("title")).strip()
        spans = [html_lib.unescape(s).strip() for s in _SPAN_RE.findall(m.group("rest") or "")]
        spans = [s for s in spans if s]
        company = spans[0] if spans else ""
        location = spans[1] if len(spans) > 1 else ""
        cards.append(
            {
                "job_id": jid,
                "title": title,
                "company": company,
                "location": location,
                "url": f"{BASE_URL}/jobs/{jid}",
                "posted_at": "",
                "description": "",
            }
        )
    return cards


def _location_from_posting(posting: dict[str, Any]) -> str:
    loc = posting.get("jobLocation")
    if isinstance(loc, list):
        loc = loc[0] if loc else None
    if isinstance(loc, dict):
        addr = loc.get("address") or {}
        if isinstance(addr, dict):
            parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
            text = ", ".join(str(p) for p in parts if p)
            if text:
                return text
        if loc.get("name"):
            return str(loc["name"])
    if isinstance(loc, str):
        return loc
    return ""


def parse_job_posting(html_text: str, fallback_url: str = "") -> dict[str, str] | None:
    """Extract the schema.org JobPosting from a The Hub job page."""
    for block in _LDJSON_RE.findall(html_text or ""):
        raw = (block or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            org = item.get("hiringOrganization")
            company = str((org or {}).get("name") if isinstance(org, dict) else (org or ""))
            description = _TAG_RE.sub(" ", html_lib.unescape(str(item.get("description") or "")))
            description = re.sub(r"\s+", " ", description).strip()
            return {
                "title": str(item.get("title") or "").strip(),
                "company": company.strip(),
                "location": _location_from_posting(item),
                "posted_at": str(item.get("datePosted") or "")[:10],
                "url": str(item.get("url") or fallback_url),
                "description": description[:1500],
            }
    return None


def fetch_job(job_id: str, timeout: int = 30) -> dict[str, str] | None:
    """Fetch and parse one The Hub job page."""
    url = f"{BASE_URL}/jobs/{job_id}"
    try:
        page = _get(url, timeout=timeout)
    except Exception:
        return None
    parsed = parse_job_posting(page, fallback_url=url)
    if not parsed:
        return None
    parsed["job_id"] = job_id
    parsed["url"] = f"{BASE_URL}/jobs/{job_id}"
    return parsed


def search_jobs(query: str, limit: int = 20, fetch_details: bool = True, timeout: int = 30) -> list[dict[str, str]]:
    """Search The Hub for ``query`` and return job records.

    The listing cards supply title/company/location/id; detail pages are fetched only
    for the cards kept (up to ``limit``) to read datePosted and description.
    """
    listing_url = f"{BASE_URL}/jobs?search={quote_plus(query)}"
    try:
        listing = _get(listing_url, timeout=timeout)
    except Exception:
        return []
    cards = parse_listing_cards(listing)[: max(1, int(limit))]
    records: list[dict[str, str]] = []
    for card in cards:
        if fetch_details:
            detail = fetch_job(card["job_id"], timeout=timeout)
            if detail:
                detail["title"] = detail.get("title") or card["title"]
                detail["company"] = card["company"] or detail.get("company", "")
                detail["location"] = detail.get("location") or card["location"]
                records.append(detail)
                continue
        records.append(card)
    return records
