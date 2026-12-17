"""Teamtailor discovery through each career site's public ``/jobs.json`` feed.

Every Teamtailor career site — on a ``<tenant>.teamtailor.com`` subdomain or a custom
domain — publishes a JSON Feed 1.1 document at ``/jobs.json`` with no API key:

    GET https://{host}/jobs.json      → { version, title, items[], next_url? }

Each item carries ``title``, ``url``, ``date_published``, ``content_html`` and an embedded
schema.org ``_jobposting`` object whose ``identifier.value`` is the numeric job id that
matches the number in the job URL. 100 items per page; follow ``next_url`` while present.

Only discovery lives here. Teamtailor's write API needs an employer key, and the apply
form is the tenant's own hosted page.
"""

from __future__ import annotations

import re
from typing import Any

from curl_cffi import requests as cr

_FEED_RE = re.compile(r"^https?://([^/]+)/jobs\.json")


def feed_url(host: str) -> str:
    """Accept a bare host, a career-site URL, or a job URL; return the jobs.json URL."""
    h = (host or "").strip().rstrip("/")
    if not h:
        raise ValueError("empty host")
    if h.startswith("http"):
        m = re.match(r"https?://([^/]+)", h)
        if not m:
            raise ValueError(f"bad host {host!r}")
        h = m.group(1)
    return f"https://{h}/jobs.json"


def parse_feed(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Normalise one jobs.json page into queue records."""
    out: list[dict[str, str]] = []
    for it in payload.get("items") or []:
        jp = it.get("_jobposting") or {}
        ident = jp.get("identifier") or {}
        job_id = str(ident.get("value") or it.get("id") or "").strip()
        title = str(it.get("title") or "").strip()
        url = str(it.get("url") or "").strip()
        if not job_id or not title or not url:
            continue
        org = (jp.get("hiringOrganization") or {}).get("name") or payload.get("title") or ""
        locs = []
        for loc in (jp.get("jobLocation") or []):
            addr = (loc or {}).get("address") or {}
            parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
            locs.append(", ".join(p for p in parts if p))
        out.append({
            "ats": "teamtailor",
            "source": "teamtailor_feed",
            "job_id": job_id,
            "title": title,
            "company": str(org).strip(),
            "url": url,
            "location": "; ".join(locs)[:120],
            "posted_at": str(it.get("date_published") or jp.get("datePosted") or ""),
            "valid_through": str(jp.get("validThrough") or ""),
        })
    return out


def fetch_jobs(host: str, max_pages: int = 5, timeout: int = 25) -> list[dict[str, str]]:
    """Fetch every page of a Teamtailor board and return normalised records."""
    url: str | None = feed_url(host)
    out: list[dict[str, str]] = []
    pages = 0
    seen: set[str] = set()
    while url and pages < max_pages:
        resp = cr.get(url, impersonate="chrome124", timeout=timeout,
                      headers={"Accept": "application/json"})
        if resp.status_code != 200:
            break
        try:
            payload = resp.json()
        except Exception:
            break
        for rec in parse_feed(payload):
            if rec["job_id"] in seen:
                continue
            seen.add(rec["job_id"])
            out.append(rec)
        pages += 1
        nxt = payload.get("next_url")
        url = nxt if isinstance(nxt, str) and nxt.startswith("http") else None
    return out
