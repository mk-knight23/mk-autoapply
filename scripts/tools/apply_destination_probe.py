"""Resolve where a portal's listings actually apply, then route employer links to the ATS queue.

A Glassdoor or SimplyHired listing is not an application channel by itself: the button
either hands off to the employer's ATS or opens an Indeed apply flow. This tool opens
listings from a portal queue, follows the apply control, and records the real destination.

With --route, URLs that land on a supported ATS are appended to the ATS overflow queue so
the existing drivers can submit them.

    .venv/bin/python scripts/tools/apply_destination_probe.py glassdoor GB --limit 8
    .venv/bin/python scripts/tools/apply_destination_probe.py simplyhired US --limit 8 --route
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.browser import get_context

ATS_HOSTS = {
    "greenhouse": ("greenhouse.io", "boards.greenhouse.io", "job-boards.greenhouse.io"),
    "lever": ("lever.co", "jobs.lever.co"),
    "ashby": ("ashbyhq.com", "jobs.ashbyhq.com"),
    "workable": ("workable.com", "apply.workable.com"),
    "workday": ("myworkdayjobs.com", "workday.com"),
    "smartrecruiters": ("smartrecruiters.com",),
    "icims": ("icims.com",),
    "successfactors": ("successfactors.com", "sapsf.com"),
    "taleo": ("taleo.net",),
}


def classify(url: str) -> str:
    host = (re.sub(r"^https?://", "", url or "").split("/")[0] or "").lower()
    if not host:
        return "none"
    for name, hosts in ATS_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name
    if "indeed.com" in host:
        return "indeed"
    if "glassdoor" in host:
        return "glassdoor_flow"
    if "simplyhired" in host:
        return "simplyhired_flow"
    return "employer_site"


APPLY_CONTROLS = [
    '[data-test="applyButton"]',
    'button[data-test="applyButton"]',
    'a[data-test="applyButton"]',
    '[data-test="apply-button"]',
    'button:has-text("Apply now")',
    'a:has-text("Apply now")',
    'button:has-text("Easy Apply")',
    'a:has-text("Easy Apply")',
    'button:has-text("Apply")',
    'a:has-text("Apply")',
]

_EXTRACT_LINKS = r"""
() => {
  const out = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const h = a.getAttribute('href') || '';
    if (/(greenhouse|lever\.co|ashbyhq|workable|myworkdayjobs|icims|taleo|smartrecruiters|successfactors)/i.test(h)) {
      out.push(h);
    }
  }
  return out.slice(0, 8);
}
"""


def probe_one(page, url: str) -> dict:
    page.goto(url, wait_until="domcontentloaded", timeout=40000)
    page.wait_for_timeout(2600)

    # Direct employer/ATS anchors present on the page
    direct = page.evaluate(_EXTRACT_LINKS) or []
    for link in direct:
        kind = classify(link)
        if kind not in ("employer_site", "none", "glassdoor_flow", "simplyhired_flow"):
            return {"class": kind, "url": link, "how": "anchor_on_listing"}

    # Otherwise press the apply control and read where it goes
    for sel in APPLY_CONTROLS:
        loc = page.locator(sel).first
        try:
            if loc.count() == 0 or not loc.is_visible():
                continue
        except Exception:
            continue
        href = ""
        try:
            href = loc.get_attribute("href") or ""
        except Exception:
            pass
        if href:
            resolved = urljoin(page.url, href)
            # The href is usually a portal redirect, so the destination only appears
            # after following it. Classifying the href alone reports "none" for every
            # listing and hides the employer ATS entirely.
            page.goto(resolved, wait_until="domcontentloaded", timeout=40000)
            page.wait_for_timeout(2800)
            final = page.url or resolved
            if "smartapply.indeed.com" in final:
                return {"class": "indeed", "url": final, "how": f"redirect:{sel}"}
            kind = classify(final)
            if kind not in ("glassdoor_flow", "simplyhired_flow", "none"):
                return {"class": kind, "url": final, "how": f"redirect:{sel}"}
            return {"class": kind, "url": final, "how": f"redirect_same_portal:{sel}"}
        try:
            loc.click(timeout=4000)
            page.wait_for_timeout(3200)
        except Exception:
            continue
        if "smartapply.indeed.com" in (page.url or ""):
            return {"class": "indeed", "url": page.url, "how": "clicked_to_smartapply"}
        for other in page.context.pages:
            if "smartapply.indeed.com" in (other.url or ""):
                return {"class": "indeed", "url": other.url, "how": "new_tab_smartapply"}
        return {"class": classify(page.url), "url": page.url, "how": f"clicked:{sel}"}

    return {"class": "no_apply_control", "url": page.url, "how": "none"}

def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    portal, cc = sys.argv[1], sys.argv[2].upper()
    limit = 8
    route = "--route" in sys.argv
    if "--limit" in sys.argv:
        try:
            limit = int(sys.argv[sys.argv.index("--limit") + 1])
        except (IndexError, ValueError):
            pass

    qpath = ROOT / "queue" / f"portal_{portal}_{cc.lower()}.jsonl"
    if not qpath.exists():
        print(f"missing queue: {qpath}")
        return 2
    records = [json.loads(l) for l in qpath.read_text(encoding="utf-8").splitlines() if l.strip()]
    sample = records[:limit]

    results = []
    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True) as (_ctx, page):
        for rec in sample:
            try:
                dest = probe_one(page, rec["url"])
            except Exception as exc:
                dest = {"class": "error", "url": rec["url"], "how": str(exc).splitlines()[0][:90]}
            dest["title"] = rec.get("title", "")[:60]
            results.append(dest)
            print(f"{dest['class']:16} {dest['how'][:28]:30} {dest['title'][:44]}", flush=True)
            if dest["class"] == "no_apply_control":
                btns = page.evaluate(
                    "() => [...document.querySelectorAll('button, a[role=\"button\"]')]"
                    ".map(b => (b.innerText||'').replace(/\\s+/g,' ').trim())"
                    ".filter(t => t).slice(0, 12)"
                )
                print(f"    buttons: {btns}", flush=True)
                print(f"    signed_out_hint: {'sign in' in (page.content() or '').lower()}", flush=True)

    print("\n=== destination distribution ===")
    for k, v in Counter(r["class"] for r in results).most_common():
        print(f"  {v:3}  {k}")

    routable = [r for r in results if r["class"] not in
                ("indeed", "glassdoor_flow", "simplyhired_flow", "none", "no_apply_control", "error")]
    print(f"\nroutable to ATS: {len(routable)}/{len(results)}")

    if route and routable:
        out = ROOT / "queue" / "ats_overflow.jsonl"
        existing = set()
        if out.exists():
            for line in out.read_text(encoding="utf-8").splitlines():
                try:
                    existing.add(json.loads(line).get("url", ""))
                except json.JSONDecodeError:
                    continue
        added = 0
        with out.open("a", encoding="utf-8") as fh:
            for r in routable:
                if r["url"] in existing:
                    continue
                fh.write(json.dumps({
                    "source": portal,
                    "country": cc,
                    "title": r.get("title", ""),
                    "company": "",
                    "url": r["url"],
                    "ats": r["class"],
                }) + "\n")
                existing.add(r["url"])
                added += 1
        print(f"queued to ats_overflow.jsonl: {added}")

    (ROOT / "logs" / f"destination_{portal}_{cc.lower()}.json").write_text(
        json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
