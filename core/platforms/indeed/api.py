"""Indeed job discovery through their GraphQL API instead of HTML scraping.

Technique taken from python-jobspy (github.com/speedyapply/JobSpy), which drives
`https://apis.indeed.com/graphql` with the mobile-app headers rather than parsing the
SPA. This returns structured jobs — stable `key`, real `dateOnIndeed`, employer name and
salary estimates — so the fragile parts of the HTML path (card selectors, missing posting
dates) disappear.

Discovery only. Applying still goes through the browser.

    .venv/bin/python -m core.platforms.indeed.api "AI Engineer" "Remote" --country GB --limit 20
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

API_URL = "https://apis.indeed.com/graphql"

# Public headers used by the Indeed iOS app; taken from python-jobspy's constant.py.
HEADERS = {
    "content-type": "application/json",
    "indeed-api-key": "161092c2017b5bbab13edb12461a62d5a833871e7cad6d9d475304573de67ac8",
    "accept": "application/json",
    "accept-language": "en-US,en;q=0.9",
    "user-agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6_1 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Indeed App 193.1"
    ),
    "indeed-app-info": "appv=193.1; appid=com.indeed.jobsearch; osv=16.6.1; os=ios; dtype=phone",
}

# country -> (subdomain, indeed-co, locale)
COUNTRIES = {
    "US": ("www", "US", "en-US"),
    "GB": ("uk", "GB", "en-GB"),
    "IN": ("in", "IN", "en-IN"),
    "AE": ("ae", "AE", "en-AE"),
    "SG": ("sg", "SG", "en-SG"),
    "CA": ("ca", "CA", "en-CA"),
    "NZ": ("nz", "NZ", "en-NZ"),
    "FR": ("fr", "FR", "fr-FR"),
}

REMOTE_KEY = "DSQF7"   # Indeed's "remote" attribute code

QUERY = """
query GetJobData {{
  jobSearch(
    {what}
    {location}
    limit: {limit}
    {cursor}
    sort: RELEVANCE
    {filters}
  ) {{
    pageInfo {{ nextCursor }}
    results {{
      job {{
        key
        title
        sourceEmployerName
        dateOnIndeed
        location {{ countryCode admin1Code city }}
        compensation {{
          estimated {{
            currencyCode
            baseSalary {{
              unitOfWork
              range {{
                ... on Range {{ min max }}
                ... on AtLeast {{ min }}
                ... on AtMost {{ max }}
                ... on Exactly {{ value }}
              }}
            }}
          }}
        }}
        employer {{ name relativeCompanyPageUrl }}
        recruit {{ viewJobUrl }}
      }}
    }}
  }}
}}
"""


@dataclass
class Job:
    job_id: str
    title: str
    company: str
    location: str
    posted_at: str
    url: str
    salary: str = ""
    raw: dict = field(default_factory=dict)


def _filters(remote_only: bool, easy_apply: bool = False, hours_old: int | None = None) -> str:
    """Build Indeed's filter list.

    Correct shape (from python-jobspy):
      filters: [ { keyword: { field: "attributes", keys: ["DSQF7"] } } ]
    Passing `attribute:` directly is rejected by the schema — that error is what
    proved the endpoint and API key still work.
    """
    parts: list[str] = []
    if hours_old:
        parts.append(f'{{ date: {{ field: "dateOnIndeed", start: "{int(hours_old)}h" }} }}')
    if remote_only:
        parts.append('{ keyword: { field: "attributes", keys: ["DSQF7"] } }')
        parts.append('{ keyword: { field: "attributes", keys: ["PAXZC"], match: MUST_NOT } }')
    if easy_apply:
        parts.append('{ keyword: { field: "indeedApplyScope", keys: ["DESKTOP"] } }')
    return f"filters: [{', '.join(parts)}]" if parts else ""


def search(keywords: str, location: str = "", country: str = "US",
           limit: int = 50, remote_only: bool = True,
           easy_apply: bool = False, hours_old: int | None = None,
           timeout: int = 30) -> list[Job]:
    """Query Indeed's GraphQL job search. Returns normalised jobs."""
    cc = country.upper()
    if cc not in COUNTRIES:
        raise ValueError(f"unsupported country {country!r}")
    subdomain, co, locale = COUNTRIES[cc]

    headers = dict(HEADERS)
    headers["indeed-co"] = co
    headers["indeed-locale"] = locale

    jobs: list[Job] = []
    cursor: str | None = None
    seen: set[str] = set()

    while len(jobs) < limit:
        cursor_clause = f'cursor: "{cursor}"' if cursor else ""
        query = QUERY.format(
            what=f"what: {json.dumps(keywords)}" if keywords else "",
            location=(f"location: {{where: {json.dumps(location)}, radius: 50, radiusUnit: MILES}}"
                      if location else ""),
            limit=min(limit - len(jobs), 100),
            cursor=cursor_clause,
            filters=_filters(remote_only, easy_apply, hours_old),
        )
        if urllib.parse.urlparse(API_URL).scheme not in {"http", "https"}:
            raise ValueError(f"Unsupported API URL scheme: {API_URL}")
        body = json.dumps({"query": query}).encode("utf-8")
        req = urllib.request.Request(API_URL, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Indeed API HTTP {exc.code}: {exc.read()[:160]!r}") from exc
        if payload.get("errors"):
            raise RuntimeError(f"Indeed API errors: {str(payload['errors'])[:200]}")
        search_data = (payload.get("data") or {}).get("jobSearch") or {}
        results = search_data.get("results") or []
        if not results:
            break

        for entry in results:
            job = entry.get("job") or {}
            key = job.get("key")
            if not key or key in seen:
                continue
            seen.add(key)
            loc = job.get("location") or {}
            where = ", ".join(p for p in (loc.get("city"), loc.get("admin1Code"),
                                          loc.get("countryCode")) if p)
            # dateOnIndeed arrives as epoch seconds, not an ISO string.
            posted_raw = job.get("dateOnIndeed")
            posted = ""
            if posted_raw:
                try:
                    # dateOnIndeed is epoch MILLIseconds.
                    ts = float(posted_raw)
                    if ts > 1e11:
                        ts /= 1000.0
                    posted = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                except (TypeError, ValueError, OSError):
                    posted = str(posted_raw)
            salary = ""
            comp = ((job.get("compensation") or {}).get("estimated") or {})
            base = comp.get("baseSalary") or {}
            rng = base.get("range") or {}
            low, high = rng.get("min"), rng.get("max") or rng.get("value")
            if low or high:
                span = f"{low or ''}-{high or ''}".strip("-")
                salary = f"{comp.get('currencyCode','')} {span}".strip()
            comp_name = str((job.get("employer") or {}).get("name") or "")
            view_url = str((job.get("recruit") or {}).get("viewJobUrl") or "")
            jobs.append(Job(
                job_id=str(key),
                title=str(job.get("title") or ""),
                company=comp_name or str(job.get("sourceEmployerName") or ""),
                location=where,
                posted_at=posted,
                url=view_url or f"https://{subdomain}.indeed.com/viewjob?jk={key}",
                salary=salary,
                raw=job,
            ))
            if len(jobs) >= limit:
                break

        cursor = (search_data.get("pageInfo") or {}).get("nextCursor")
        if not cursor:
            break

    return jobs


def to_queue_records(jobs: list[Job], country: str) -> list[dict]:
    """Shape API results like the portal queue records the rest of the engine expects.

    `recruit.viewJobUrl` is often an employer or SEO page, not the apply entry, so the
    queue URL is built from the job key against the market's viewjob endpoint — that is
    the page that carries the "Apply with Indeed" control.
    """
    subdomain = COUNTRIES[country.upper()][0]
    out = []
    for j in jobs:
        # recruit.viewJobUrl is the employer/partner URL when the posting is hosted
        # off-Indeed. Those are the highest-value links we can get: they go straight to
        # the employer's ATS, which responds at roughly twice the board's rate.
        direct = j.url or ""
        host = ""
        try:
            host = urllib.parse.urlsplit(direct).hostname or ""
        except ValueError:
            host = ""
        is_offsite = bool(host) and "indeed." not in host
        out.append({
            "source": "indeed",
            "country": country.upper(),
            "job_id": f"indeed:{country.lower()}:{j.job_id}",
            "title": j.title[:160],
            "company": j.company[:120],
            "location": j.location[:120],
            "posted_at": j.posted_at,
            "salary": j.salary,
            "url": f"https://{subdomain}.indeed.com/viewjob?jk={j.job_id}",
            "canonical_url": direct,
            "direct_url": direct if is_offsite else "",
            "apply_destination": "employer_or_ats" if is_offsite else "indeed",
        })
    return out


def main() -> int:
    args = sys.argv[1:]
    keywords = args[0] if args else "AI Engineer"
    location = args[1] if len(args) > 1 else "Remote"
    country = "US"
    limit = 10
    if "--country" in args:
        country = args[args.index("--country") + 1]
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])

    jobs = search(keywords, location, country, limit)
    print(f"{len(jobs)} jobs from indeed {country} (GraphQL)\n")
    for j in jobs[:limit]:
        print(f"  {j.posted_at[:10]:12} {j.title[:52]:54} {j.company[:24]:26} {j.salary[:18]}")
    if jobs:
        print(f"\nsample url: {jobs[0].url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
