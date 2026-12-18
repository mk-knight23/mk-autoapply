"""Discover Dubai / UAE jobs on NaukriGulf (browser-rendered) and queue them.

NaukriGulf listings are JS-rendered, so this uses the shared persistent Chrome session.
Each card is an anchor `a.info-position` whose href ends with `...-jid-<jobid>`; the URL
itself carries location and company slug.

Native "Easy Apply" on NaukriGulf requires a logged-in NaukriGulf account; without a
session the queued jobs are marked ``apply_destination: naukrigulf_login_required`` and
the applier skips them (never fakes a login). Once a session exists in user_data/, the
same queue can be submitted with the existing browser form engine.

    .venv/bin/python scripts/tools/discover_naukrigulf.py --keywords ai-engineer,machine-learning --limit 30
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

_AI_TITLE = re.compile(
    r"\b(ai|a\.i\.?|artificial intelligence|machine learning|ml engineer|deep learning|llm|genai|generative|"
    r"data scientist|data science|nlp|computer vision|mlops|prompt engineer|agentic)\b",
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
        "apply_destination": "naukrigulf_login_required",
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


def main() -> int:
    args = sys.argv[1:]

    def arg(name: str, default: str = "") -> str:
        return args[args.index(name) + 1] if name in args else default

    keywords = [k.strip() for k in (arg("--keywords", "ai-engineer,machine-learning,data-scientist,llm") or "").split(",") if k.strip()]
    limit = int(arg("--limit", "30") or 30)
    location = arg("--location", "dubai").strip().lower() or "dubai"

    from core.common.browser import get_context

    existing = load_existing_ids()
    added = 0
    seen_total = 0
    with get_context(profile_dir="./user_data", headless=False, keep_open=True, new_tab=True) as (_ctx, page):
        for kw in keywords:
            for suffix in (f"-jobs-in-{location}", "-jobs"):
                url = f"https://www.naukrigulf.com/{kw}{suffix}"
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(3500)
                    cards = page.evaluate(
                        "() => [...document.querySelectorAll('a.info-position')].map(a => ({href: a.href, text: (a.innerText || '').trim()}))"
                    )
                except Exception as exc:
                    print(f"[naukrigulf] {url}: {str(exc).splitlines()[0][:100]}")
                    continue
                kept = 0
                for card in cards or []:
                    rec = parse_card(card.get("href") or "", card.get("text") or "")
                    if not rec:
                        continue
                    seen_total += 1
                    if not _AI_TITLE.search(rec["title"]):
                        continue
                    if rec["job_id"] in existing:
                        continue
                    rec["search_keyword"] = kw
                    QUEE = QUEUE
                    QUEE.parent.mkdir(parents=True, exist_ok=True)
                    with QUEE.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    existing.add(rec["job_id"])
                    added += 1
                    kept += 1
                    if added >= limit:
                        break
                print(f"[naukrigulf] {url}: cards={len(cards or [])} AI-kept-new={kept}")
                if added >= limit:
                    break
            if added >= limit:
                break
    print(f"[naukrigulf] scanned={seen_total} queued_new={added} -> {QUEUE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
