"""Portal assistor: fill applications across Indeed, Glassdoor and SimplyHired.

The four aggregator portals share one underlying apply flow (Indeed Apply), and that
flow is gated: its step transitions need a reCAPTCHA token a synthetic click cannot
produce. So this does everything except the transition — it opens the job, presses
Apply, walks the form, fills every field it has an answer for, and leaves the completed
tab open. One human click finishes it.

What it does NOT do: click Continue, click Submit, solve a CAPTCHA, or answer a trap.

    .venv/bin/python scripts/tools/portal_assist.py --batch 5
    .venv/bin/python scripts/tools/portal_assist.py --source glassdoor --country GB --batch 5
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.answers import load_answers
from core.common.browser import get_context
from core.platforms.indeed.driver import _fill_smartapply_step, is_blocked

# Where each source's listings live and how its apply control looks.
SOURCES = {
    "indeed": {"queue": None, "apply": [
        'a[data-testid="viewjob-indeed-apply"]',
        'button:has-text("Apply with Indeed")',
        'a:has-text("Apply with Indeed")',
    ]},
    "glassdoor": {"queue": "portal_glassdoor_{cc}.jsonl", "apply": [
        '[data-test="applyButton"]',
        'button:has-text("Easy Apply")',
        'a:has-text("Easy Apply")',
        'button:has-text("Apply")',
        'a:has-text("Apply")',
    ]},
    "simplyhired": {"queue": "portal_simplyhired_{cc}.jsonl", "apply": [
        'a:has-text("Apply")',
        'button:has-text("Apply")',
    ]},
}

CONTINUE_LIKE = ('continue', 'next', 'review your application', 'save and continue')


def load_queue(source: str, country: str) -> list[dict]:
    tmpl = SOURCES[source]["queue"]
    if not tmpl:
        return []
    path = ROOT / "queue" / tmpl.format(cc=country.lower())
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def already_handled() -> set[str]:
    """Job ids already filled by the assistor, so a rerun does not duplicate tabs."""
    p = ROOT / "logs" / "assisted.jsonl"
    done: set[str] = set()
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                if rec.get("status") in ("awaiting_submit", "needs_login"):
                    done.add(rec.get("job_id", ""))
            except json.JSONDecodeError:
                continue
    return done


def record(job_id: str, source: str, title: str, url: str, status: str, reason: str = "") -> None:
    p = ROOT / "logs" / "assisted.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "job_id": job_id, "source": source, "title": title[:80],
            "url": url, "status": status, "reason": reason[:120],
        }, ensure_ascii=False) + "\n")


def press_apply(page, source: str) -> dict:
    """Press the portal's apply control. Returns how the flow responded."""
    for sel in SOURCES[source]["apply"]:
        loc = page.locator(sel).first
        try:
            if loc.count() == 0 or not loc.is_visible(timeout=1500):
                continue
        except Exception:
            continue
        href = ""
        try:
            href = loc.get_attribute("href") or ""
        except Exception:
            pass
        if href and "smartapply.indeed.com" in href:
            page.goto(href, wait_until="domcontentloaded", timeout=40000)
            return {"flow": "smartapply"}
        try:
            loc.click(timeout=4000)
        except Exception:
            continue
        page.wait_for_timeout(3500)
        if "smartapply.indeed.com" in (page.url or ""):
            return {"flow": "smartapply"}
        for other in page.context.pages:
            if "smartapply.indeed.com" in (other.url or ""):
                return {"flow": "smartapply_other_tab", "page": other}
        body = (page.content() or "").lower()
        if "sign in" in body and "password" in body:
            return {"flow": "login_required"}
        if is_blocked(page):
            return {"flow": "captcha"}
        return {"flow": "in_portal", "url": page.url}
    return {"flow": "no_apply_control"}


def main() -> int:
    args = sys.argv[1:]
    batch = 5
    if "--batch" in args:
        batch = int(args[args.index("--batch") + 1])
    source_filter = None
    if "--source" in args:
        source_filter = args[args.index("--source") + 1].lower()
    country_filter = None
    if "--country" in args:
        country_filter = args[args.index("--country") + 1].upper()

    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = load_answers(str(ROOT / "answers.json"))
    done = already_handled()

    plan: list[tuple[str, str, dict]] = []
    for source in ([source_filter] if source_filter else ["glassdoor", "simplyhired"]):
        countries = [country_filter] if country_filter else (
            ["gb", "nz", "fr"] if source == "glassdoor" else ["ca", "us"])
        for cc in countries:
            for rec in load_queue(source, cc):
                if rec.get("job_id") in done:
                    continue
                plan.append((source, cc, rec))
    if not plan:
        print("Nothing queued for those sources. Run discovery first:")
        print("  .venv/bin/python scripts/run.py --platform glassdoor")
        print("  .venv/bin/python scripts/run.py --platform simplyhired")
        return 2

    print(f"assistor: {len(plan)} candidate listings, filling up to {batch} this pass", flush=True)
    filled = 0
    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True) as (ctx, _p):
        for source, cc, rec in plan:
            if filled >= batch:
                break
            if (ROOT / "STOP").exists():
                print("STOP present — halting.", flush=True)
                break
            tab = None
            try:
                tab = ctx.new_page()
                tab.goto(rec["url"], wait_until="domcontentloaded", timeout=45000)
                tab.wait_for_timeout(3000)

                pressed = press_apply(tab, source)
                flow = pressed.get("flow")
                if flow in ("login_required", "captcha", "no_apply_control", "in_portal"):
                    record(rec["job_id"], source, rec.get("title", ""), rec["url"], flow)
                    print(f"  {flow:18} {rec.get('title','')[:50]}", flush=True)
                    tab.close()
                    continue
                target = pressed.get("page") or tab
                try:
                    target.wait_for_selector('input[name="names-first-name"], form input',
                                             timeout=25000)
                except Exception:
                    pass
                target.wait_for_timeout(1200)

                ok, reason = _fill_smartapply_step(
                    root=target, page=target, answer_bank=answers, profile=profile,
                    answers_path=str(ROOT / "logs" / "unknown_questions.json"),
                    job_title=rec.get("title", ""), company=rec.get("company", ""),
                )
                status = "awaiting_submit" if ok else "blocked_question"
                record(rec["job_id"], source, rec.get("title", ""), target.url or rec["url"],
                       status, reason or "")
                print(f"  {status:18} {rec.get('title','')[:50]}"
                      f"{('  <-- ' + reason[:60]) if reason else ''}", flush=True)
                if ok:
                    filled += 1
                else:
                    tab.close()
            except Exception as exc:
                record(rec["job_id"], source, rec.get("title", ""), rec["url"],
                       "error", str(exc).splitlines()[0][:100])
                print(f"  error              {str(exc).splitlines()[0][:70]}", flush=True)
                if tab:
                    try:
                        tab.close()
                    except Exception:
                        pass

    print(f"\ncompleted forms left open for your click: {filled}", flush=True)
    print("Review each tab and press Submit. The assistor never presses it.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
