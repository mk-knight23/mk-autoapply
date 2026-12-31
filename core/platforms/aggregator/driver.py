"""Aggregator drivers: Glassdoor and SimplyHired, across countries.

These portals are *discovery* sources. Both route the actual application elsewhere —
Glassdoor Easy Apply depends on a connected Indeed account, and SimplyHired's One Touch
Apply is Indeed underneath — so this module never submits. It normalises listings,
records them in a per-portal queue, and marks where the real application lives.

One engine parameterised by country, because the portal markup is identical across
regional domains; only the host, currency and legal phrasing change.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse

if str(Path(__file__).resolve().parent.parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from playwright.sync_api import Page

from core.geo.countries import COUNTRIES
from core.common.target_roles import title_matches

# Portal entry points. Adding a country is a data change, not a code change.
PORTALS: dict[str, dict[str, Any]] = {
    "glassdoor": {
        "hosts": {
            "GB": "www.glassdoor.co.uk",
            "US": "www.glassdoor.com",
            "CA": "www.glassdoor.ca",
            "AU": "www.glassdoor.com.au",
            "IE": "www.glassdoor.ie",
            "DE": "www.glassdoor.de",
            "IN": "www.glassdoor.co.in",
            "SG": "www.glassdoor.sg",
            "NZ": "www.glassdoor.co.nz",
            "FR": "www.glassdoor.fr",
        },
        "apply_note": "Easy Apply requires a connected Indeed account; otherwise redirects to the employer",
    },
    "simplyhired": {
        "hosts": {
            "US": "www.simplyhired.com",
            "CA": "www.simplyhired.ca",
            "GB": "www.simplyhired.co.uk",
        },
        "apply_note": "One Touch Apply is Indeed underneath; otherwise redirects to the employer",
    },
}

_EXTRACT_SIMPLYHIRED = r"""
() => {
  const out = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.getAttribute('href') || '';
    if (!/(\/job\/|viewjob|jk=|\/rc\/)/i.test(href)) continue;
    const title = (a.innerText || '').replace(/\s+/g, ' ').trim();
    if (!title || title.length < 4) continue;
    const card = a.closest('li, article, [data-test]') || a.parentElement;
    const text = ((card && card.innerText) || '').split('\n').map(s => s.trim()).filter(Boolean);
    const company = text.find(t => t !== title && t.length > 1 && t.length < 70 && !/^\$|^£|^\d/.test(t)) || '';
    let abs = href;
    try { abs = new URL(href, location.href).href; } catch (e) { continue; }
    if (seen.has(abs)) continue;
    seen.add(abs);
    out.push({ title, company, url: abs });
  }
  return out.slice(0, 60);
}
"""

_EXTRACT_GLASSDOOR = r"""
() => {
  const out = [];
  const seen = new Set();
  // Glassdoor job pages live at /job-listing/<slug>-JV_... and the apply redirect at
  // /partner/jobListing.htm. Matching "/job/" alone catches only the site's own
  // search pages ("Jobs", "Search") and yields records that are not listings.
  const isJob = h => /\/job-listing\/|partner\/jobListing/i.test(h)
                  && !/\/Job\/.*SRCH_/i.test(h);
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.getAttribute('href') || '';
    if (!isJob(href)) continue;
    let abs = href;
    try { abs = new URL(href, location.href).href; } catch (e) { continue; }
    if (seen.has(abs)) continue;
    const card = a.closest('li, article, [data-test]') || a.parentElement;
    let title = (a.innerText || '').replace(/\s+/g, ' ').trim();
    if (title.length < 4 && card) {
      const h = card.querySelector('h2, h3, [class*="jobTitle"]');
      title = h ? (h.innerText || '').replace(/\s+/g, ' ').trim() : '';
    }
    if (!title || title.length < 4) continue;
    seen.add(abs);
    const compEl = card && card.querySelector('[class*="EmployerProfile"], [data-test="employer-name"], [class*="employerName"]');
    const locEl = card && card.querySelector('[class*="location"], [data-test="emp-location"]');
    out.push({
      title,
      company: (compEl && compEl.innerText || '').replace(/\s+/g, ' ').trim(),
      location: (locEl && locEl.innerText || '').replace(/\s+/g, ' ').trim(),
      url: abs,
    });
  }
  return out.slice(0, 80);
}
"""

_EXTRACT = _EXTRACT_SIMPLYHIRED  # backwards-compatible default


def build_search_url(portal: str, country_code: str, keywords: str,
                     location: str = "", page_num: int = 1) -> str:
    """Construct a country-specific search URL for a portal."""
    cfg = PORTALS[portal]
    host = cfg["hosts"].get(country_code.upper())
    if not host:
        raise ValueError(f"{portal} has no host for country {country_code!r}")
    if portal == "glassdoor":
        slug = re.sub(r"[^a-z0-9]+", "-", keywords.lower()).strip("-")
        offset = f"KO0,{len(slug)}"
        suffix = f"_IP{page_num}" if page_num > 1 else ""
        base = f"https://{host}/Job/{slug}-jobs-SRCH_{offset}{suffix}.htm"
        return base + (f"?locKeyword={quote_plus(location)}" if location else "")
    # simplyhired
    url = f"https://{host}/search?q={quote_plus(keywords)}"
    if location:
        url += f"&l={quote_plus(location)}"
    if page_num > 1:
        url += f"&pn={page_num}"
    # SimplyHired US now redirects /search to a JS /discover swipe UI with no crawlable
    # job links; &view=classic keeps the classic server-rendered listing cards.
    if portal == "simplyhired" and host.endswith("simplyhired.com"):
        url += "&view=classic"
    return url


def normalise(portal: str, raw: dict[str, Any], country_code: str) -> dict[str, Any]:
    """Turn a raw extracted card into one normalised discovery record."""
    country = COUNTRIES.get(country_code.upper())
    url = str(raw.get("url") or "")
    host = (urlparse(url).hostname or "").lower()
    # Where will the application actually happen?
    if "indeed.com" in host:
        destination = "indeed"
    elif portal == "glassdoor" and "glassdoor" in host:
        destination = "glassdoor_job_page"   # resolved to indeed/employer on the job page
    elif portal == "simplyhired" and "simplyhired" in host:
        destination = "simplyhired_job_page"
    else:
        destination = "employer_or_ats"
    parsed = urlparse(url)
    qs = parse_qs(parsed.query or "")
    qid = (qs.get("jk") or qs.get("jobListingId") or qs.get("jobKey") or [""])[0]
    job_key = (re.sub(r"[^A-Za-z0-9]+", "-", str(qid)).strip("-") or re.sub(r"[^A-Za-z0-9]+", "-", parsed.path).strip("-"))[-48:] or url
    return {
        "source": portal,
        "country": country.code if country else country_code.upper(),
        "currency": country.currency if country else "",
        "job_id": f"{portal}:{country_code.lower()}:{job_key}",
        "title": str(raw.get("title") or "").strip()[:160],
        "company": str(raw.get("company") or "").strip()[:120],
        "url": url,
        "apply_destination": destination,
    }


def discover(page: Page, portal: str, country_code: str, keywords: str,
             location: str = "", max_pages: int = 1) -> list[dict[str, Any]]:
    """Scrape normalised listings for one portal/country. Never applies."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page_num in range(1, max(1, int(max_pages)) + 1):
        url = build_search_url(portal, country_code, keywords, location, page_num)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3200)
        cards = page.evaluate(_EXTRACT_GLASSDOOR if portal == "glassdoor" else _EXTRACT_SIMPLYHIRED) or []
        if not cards:
            break
        for raw in cards:
            rec = normalise(portal, raw, country_code)
            if rec["job_id"] in seen or not rec["title"]:
                continue
            # Simple role gate (no scoring): only selected target roles are queued.
            if not title_matches(rec["title"]):
                continue
            seen.add(rec["job_id"])
            found.append(rec)
    return found


def append_queue(records: list[dict[str, Any]], path: str) -> int:
    """Append discovery records to a JSONL queue, skipping ids already present."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    from core.common.filelock import locked_path

    added = 0
    with locked_path(p):
        existing: set[str] = set()
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    existing.add(json.loads(line).get("job_id", ""))
                except json.JSONDecodeError:
                    continue
        with p.open("a", encoding="utf-8") as fh:
            for rec in records:
                if rec["job_id"] in existing:
                    continue
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                existing.add(rec["job_id"])
                added += 1
    return added
