"""SimplyHired discovery from the server-rendered __NEXT_DATA__ payload.

Research finding: SimplyHired is not a client-only SPA. `GET /search?q=...&l=...` returns
full HTML containing a Next.js `__NEXT_DATA__` JSON blob at
`props.pageProps.jobs[]` — roughly 20 objects per page with jobKey, title, company,
salaryInfo, jobTypes, remoteAttributes, indeedApply and `dateOnIndeed` (epoch ms, the same
field name Indeed's own schema uses, which is consistent with SimplyHired running on
Indeed's backend).

That replaces HTML card scraping with one structured read: no browser, no selectors.

Discovery only. Applications route through Indeed Apply, which the walker handles.

    .venv/bin/python -m core.platforms.simplyhired.driver "AI Engineer" "Remote" --country US
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

HOSTS = {
    "US": "www.simplyhired.com",
    "CA": "www.simplyhired.ca",
    "GB": "www.simplyhired.co.uk",
}

HEADERS = {
    "user-agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "accept": "text/html,application/xhtml+xml",
    "accept-language": "en-US,en;q=0.9",
}

NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)


@dataclass
class Job:
    job_id: str
    title: str
    company: str
    location: str
    posted_at: str
    url: str
    salary: str = ""
    indeed_apply: bool = False


def _posted(v) -> str:
    """dateOnIndeed is epoch milliseconds, exactly as on Indeed."""
    if not v:
        return ""
    try:
        ts = float(v)
        if ts > 1e11:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return str(v)


def search(keywords: str, location: str = "", country: str = "US",
           page: int = 1, timeout: int = 30) -> list[Job]:
    cc = country.upper()
    if cc not in HOSTS:
        raise ValueError(f"unsupported country {country!r}")
    host = HOSTS[cc]
    url = f"https://{host}/search?q={urllib.parse.quote_plus(keywords)}"
    if location:
        url += f"&l={urllib.parse.quote_plus(location)}"
    if page > 1:
        url += f"&pn={page}"

    req_headers = dict(HEADERS)
    # Plain urllib is fingerprinted and refused; SimplyHired sits behind the same edge as
    # Indeed, so the request needs Chrome's TLS/JA3 shape. curl_cffi is already a project
    # dependency (used by the Wellfound client).
    try:
        from curl_cffi import requests as curl_requests
        resp = curl_requests.get(url, headers=req_headers, impersonate="chrome124", timeout=timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"SimplyHired HTTP {resp.status_code} for {url}")
        html = resp.text
    except ImportError:
        if urllib.parse.urlparse(url).scheme not in {"http", "https"}:
            raise ValueError(f"Unsupported URL scheme: {url}")
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310
                html = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"SimplyHired HTTP {exc.code} for {url}") from exc

    match = NEXT_DATA_RE.search(html)
    if not match:
        # Silent [] here is what made this look like "no jobs" when the request had
        # actually been served a consent/challenge page. Surface the shape instead.
        title_m = re.search(r"<title>(.*?)</title>", html, re.S)
        title_preview = title_m.group(1)[:60] if title_m else "?"
        print(f"[simplyhired] no __NEXT_DATA__ in {len(html)} bytes from {url} "
              f"(title={title_preview})",
              flush=True)
        return []
    data = json.loads(match.group(1))
    raw_jobs = (((data.get("props") or {}).get("pageProps") or {}).get("jobs") or [])

    out: list[Job] = []
    for raw in raw_jobs:
        key = str(raw.get("jobKey") or "")
        if not key:
            continue
        out.append(Job(
            job_id=key,
            title=str(raw.get("title") or "")[:160],
            company=str(raw.get("company") or "")[:120],
            location=str(raw.get("location") or "")[:120],
            posted_at=_posted(raw.get("dateOnIndeed")),
            url=f"https://{host}/job/{key}",
            salary=str(raw.get("salaryInfo") or "")[:60],
            indeed_apply=bool(raw.get("indeedApply")),
        ))
    return out


def to_queue_records(jobs: list[Job], country: str) -> list[dict]:
    return [{
        "source": "simplyhired",
        "country": country.upper(),
        "job_id": f"simplyhired:{country.lower()}:{j.job_id}",
        "title": j.title,
        "company": j.company,
        "location": j.location,
        "posted_at": j.posted_at,
        "salary": j.salary,
        "url": j.url,
        "indeed_apply": j.indeed_apply,
        "apply_destination": "indeed" if j.indeed_apply else "employer_or_ats",
    } for j in jobs]


def main() -> int:
    args = sys.argv[1:]
    keywords = args[0] if args else "AI Engineer"
    location = args[1] if len(args) > 1 else "Remote"
    country = "US"
    if "--country" in args:
        country = args[args.index("--country") + 1]
    jobs = search(keywords, location, country)
    print(f"{len(jobs)} SimplyHired jobs ({country}) from __NEXT_DATA__\n")
    for j in jobs[:10]:
        tag = "INDEED" if j.indeed_apply else "ext"
        print(f"  {j.posted_at[:10]:12} {tag:7} {j.title[:46]:48} {j.company[:22]:24} {j.salary[:20]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
