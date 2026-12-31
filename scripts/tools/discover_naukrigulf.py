"""Discover Dubai / UAE jobs on NaukriGulf (browser-rendered) and queue them.

NaukriGulf search pages are server-rendered for cards but paginate by URL suffix
(``<keyword>-jobs-in-<city>-2`` = page 2), so we walk keywords x UAE locations x pages.
Every card is an ``a.info-position`` anchor ending ``...-jid-<jobid>``; location and
company slug live in the URL. AI/ML title filter + dedupe + mandatory company-guard
pre-filter keep the queue fresh and clean.

    .venv/bin/python scripts/tools/discover_naukrigulf.py --limit 150 --max-pages 3
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

QUEUE = ROOT / "queue" / "portal_naukrigulf.jsonl"

DEFAULT_KEYWORDS = (
    "ai-engineer", "machine-learning", "data-scientist", "llm", "generative-ai",
    "deep-learning", "nlp", "computer-vision", "mlops", "artificial-intelligence",
    "ai-developer", "data-engineer",
)
DEFAULT_LOCATIONS = ("dubai", "abu-dhabi", "uae")
UAE_LOC_MARKERS = ("dubai", "abu dhabi", "uae", "sharjah", "ajman", "al ain", "ras al khaimah", "fujairah", "remote")

_AI_TITLE = re.compile(
    r"\b(ai|a\.i\.?|artificial intelligence|machine learning|ml engineer|deep learning|llm|genai|generative|"
    r"data scientist|data science|nlp|computer vision|mlops|prompt engineer|agentic|ml\b|ai/ml)\b",
    re.I,
)
_EXCLUDE_TITLE = re.compile(
    r"\b(professor|assistant professor|associate professor|lecturer|faculty|dean|postdoc|arabic\b|"
    r"french\b|german\b|intern\b|internship)\b",
    re.I,
)


def parse_card(href: str, text: str) -> dict | None:
    """Turn a NaukriGulf card URL + anchor text into a normalised job record."""
    jid = ""
    m = re.search(r"-jid-([0-9a-z]+)", href, re.I)
    if m:
        jid = m.group(1)
    if not jid:
        return None
    title = (text or "").strip().split("\n", 1)[0].strip()
    if not title:
        return None
    location = ""
    company = ""
    if "-jobs-in-" in href:
        tail = href.split("-jobs-in-", 1)[1]
        tail = re.sub(r"-jid-[0-9a-z]+.*$", "", tail, flags=re.I)
        mm = re.match(r"([a-z0-9-]+?)(?:-uae)?-in-([a-z0-9-]+?)-\d+-to-\d+-years", tail, re.I)
        if mm:
            location = mm.group(1).replace("-", " ").title()
            company = " ".join(w.capitalize() if w not in ("ai", "llc", "ltd", "pvt") else w.upper() for w in mm.group(2).split("-"))
        else:
            location = tail.split("-in-", 1)[0].replace("-", " ").title()
    return {
        "source": "naukrigulf",
        "country": "AE",
        "job_id": f"naukrigulf:{jid}",
        "title": title,
        "company": company,
        "location": location or "UAE",
        "url": href,
        "apply_destination": "naukrigulf_easy_apply",
    }


def load_existing_ids(path: Path = QUEUE) -> set[str]:
    ids: set[str] = set()
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    ids.add(str(json.loads(line).get("job_id") or ""))
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        pass
    return ids


def build_search_url(keyword: str, location: str, page: int) -> str:
    """NaukriGulf search URL for keyword/location/page (page>=2 uses the -N suffix)."""
    kw = keyword.strip().strip("/")
    loc = location.strip().strip("/")
    base = f"https://www.naukrigulf.com/{kw}-jobs-in-{loc}" if loc else f"https://www.naukrigulf.com/{kw}-jobs"
    return base if page <= 1 else f"{base}-{page}"


def main() -> int:
    args = sys.argv[1:]

    def arg(name: str, default: str = "") -> str:
        return args[args.index(name) + 1] if name in args else default

    keywords = [k.strip() for k in (arg("--keywords", "") or "").split(",") if k.strip()] or list(DEFAULT_KEYWORDS)
    locations = [loc.strip() for loc in (arg("--locations", "") or "").split(",") if loc.strip()] or list(DEFAULT_LOCATIONS)
    limit = int(arg("--limit", "150") or 150)
    max_pages = int(arg("--max-pages", "3") or 3)
    queue_out = Path(arg("--queue", str(QUEUE)) or str(QUEUE))
    csv_path = arg("--csv", "applications.csv") or "applications.csv"
    profile_dir = arg("--profile-dir", "./user_data") or "./user_data"
    cdp_raw = arg("--cdp-port", "")
    cdp_port = int(cdp_raw) if cdp_raw.isdigit() else None

    from core.common import company_guard
    from core.common.browser import get_context

    existing = load_existing_ids(queue_out)
    try:
        idx = company_guard._applied_index(csv_path)
        blocked_ids = set(idx["by_company_id"])
    except Exception:
        blocked_ids = set()

    added = 0
    scanned = 0
    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, new_tab=True) as (_ctx, page):
        page.set_default_timeout(8000)
        for kw in keywords:
            for loc in locations:
                for pg in range(1, max_pages + 1):
                    url = build_search_url(kw, loc, pg)
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_timeout(2800)
                        cards = page.evaluate(
                            "() => [...document.querySelectorAll('a.info-position')].map(a => ({href: a.href, text: (a.innerText || '').trim()}))"
                        )
                    except Exception as exc:
                        print(f"[naukrigulf] {url}: {str(exc).splitlines()[0][:95]}", flush=True)
                        continue
                    if not cards:
                        break  # no further pages
                    kept = 0
                    for card in cards:
                        rec = parse_card(card.get("href") or "", card.get("text") or "")
                        if not rec:
                            continue
                        scanned += 1
                        if not _AI_TITLE.search(rec["title"]) or _EXCLUDE_TITLE.search(rec["title"]):
                            continue
                        if not any(marker in rec["location"].lower() for marker in UAE_LOC_MARKERS):
                            continue
                        if rec["job_id"] in existing:
                            continue
                        ids = company_guard.company_identifiers(rec["company"], rec["url"])
                        if any(i in blocked_ids for i in ids):
                            continue
                        rec["search_keyword"] = kw
                        queue_out.parent.mkdir(parents=True, exist_ok=True)
                        with queue_out.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        existing.add(rec["job_id"])
                        for i in ids:
                            blocked_ids.add(i)
                        added += 1
                        kept += 1
                        if added >= limit:
                            break
                    print(f"[naukrigulf] {kw}/{loc} p{pg}: cards={len(cards)} new={kept}", flush=True)
                    if added >= limit or len(cards) < 5:
                        break
                if added >= limit:
                    break
            if added >= limit:
                break
    print(f"[naukrigulf] scanned={scanned} queued_new={added} -> {queue_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
