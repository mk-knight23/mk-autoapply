"""Probe the regional job portals: does it load, is it logged in, where do jobs point?

Bare HTTP requests return 403 for every one of these portals, so reachability has to be
measured through the persistent logged-in Chrome. Read-only: it opens each search page
and reports what is actually there.

    .venv/bin/python scripts/tools/portal_probe.py --all
    .venv/bin/python scripts/tools/portal_probe.py https://uk.indeed.com/jobs?q=AI+Engineer
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.browser import get_context

PORTALS = [
    ("glassdoor_uk", "https://www.glassdoor.co.uk/Job/ai-engineer-jobs-SRCH_KO0,11.htm"),
    ("glassdoor_nz", "https://www.glassdoor.co.nz/Job/ai-engineer-jobs-SRCH_KO0,11.htm"),
    ("glassdoor_fr", "https://www.glassdoor.fr/Job/ai-engineer-jobs-SRCH_KO0,11.htm"),
    ("indeed_in", "https://in.indeed.com/jobs?q=AI+Engineer&l=Remote"),
    ("indeed_ae", "https://ae.indeed.com/jobs?q=AI+Engineer&l=Remote"),
    ("indeed_sg", "https://sg.indeed.com/jobs?q=AI+Engineer&l=Remote"),
    ("indeed_uk", "https://uk.indeed.com/jobs?q=AI+Engineer&l=Remote"),
    ("simplyhired_ca", "https://www.simplyhired.ca/search?q=AI+Engineer&l=Remote"),
    ("simplyhired_us", "https://www.simplyhired.com/search?q=AI+Engineer&l=Remote"),
]

BLOCK_MARKERS = ("just a moment", "verify you are human", "access denied", "unusual traffic",
                 "captcha", "are you a robot", "blocked")

DUMP = r"""
() => {
  const links = [...document.querySelectorAll('a[href]')]
    .map(a => a.getAttribute('href') || '')
    .filter(h => /job|viewjob|jk=|\/rc\/|apply/i.test(h));
  const hosts = {};
  for (const h of links) {
    let host = 'relative';
    try { host = new URL(h, location.href).host; } catch (e) {}
    hosts[host] = (hosts[host] || 0) + 1;
  }
  return {
    title: document.title,
    bodyLen: (document.body.innerText || '').length,
    preview: (document.body.innerText || '').replace(/\s+/g, ' ').slice(0, 220),
    jobLinks: links.length,
    hosts,
    sample: links.slice(0, 6),
    cards: document.querySelectorAll('[data-jk], li.react-job-listing, [data-test="jobListing"], article').length,
  };
}
"""


def probe(page, name: str, url: str) -> dict:
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(3500)
    info = page.evaluate(DUMP)
    text = (info.get("preview") or "").lower()
    title = (info.get("title") or "").lower()
    blocked = any(m in text or m in title for m in BLOCK_MARKERS)
    signed_out = any(k in text for k in ("sign in", "log in", "signin")) and info.get("jobLinks", 0) == 0
    return {
        "name": name,
        "url": url,
        "final_url": page.url,
        "blocked": blocked,
        "signed_out": signed_out,
        "cards": info.get("cards"),
        "jobLinks": info.get("jobLinks"),
        "hosts": dict(sorted((info.get("hosts") or {}).items(), key=lambda kv: -kv[1])[:4]),
        "title": (info.get("title") or "")[:70],
        "sample": info.get("sample"),
    }


def main() -> int:
    targets = PORTALS if "--all" in sys.argv else [
        (re.sub(r"[^a-z0-9]+", "_", sys.argv[1].split("/")[2].lower()), sys.argv[1])
    ]
    results = []
    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True) as (_ctx, page):
        for name, url in targets:
            try:
                r = probe(page, name, url)
            except Exception as exc:
                r = {"name": name, "url": url, "error": str(exc).splitlines()[0][:120]}
            results.append(r)
            print(json.dumps(r), flush=True)
    out = ROOT / "logs" / "portal_probe.json"
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nwritten: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
