"""Mass-apply through Glassdoor / SimplyHired / Indeed listings.

Each listing: open -> press Apply -> wait for Indeed Apply -> answer every screener
(radio groups and text) -> review -> Submit -> confirm -> record in the ledger.

This is unattended submission. It exists because the flow turned out to be automatable
once the hidden duplicate Continue buttons were identified — an earlier claim that it was
reCAPTCHA-gated was wrong.

    .venv/bin/python scripts/tools/portal_submit.py --source glassdoor --country GB --limit 5
    .venv/bin/python scripts/tools/portal_submit.py --source simplyhired --country US --limit 5
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from core.common.answers import load_answers
from core.common.browser import get_context
from core.common.logger import log_application
from core.platforms.indeed.driver import _fill_smartapply_step, is_blocked
from smartapply_walk import (CONTINUE_RE, SUBMIT_RE, confirm, fill_radio_groups,
                             state, visible_button)

APPLY = {
    "glassdoor": ['[data-test="applyButton"]', 'button:has-text("Easy Apply")',
                  'button:has-text("Apply")'],
    "simplyhired": ['a:has-text("Apply")', 'button:has-text("Apply")'],
    "indeed": ['a[data-testid="viewjob-indeed-apply"]', 'a:has-text("Apply with Indeed")'],
}


def press_apply(tab, source: str):
    """Press the portal's apply control.

    Returns (flow, page). When the portal opens Indeed Apply in a *separate* tab, that
    tab is returned and must be driven directly: navigating the original tab to the same
    URL reloads the module and loses its step state, which is exactly why SimplyHired
    stalled at 14% while Glassdoor (which navigates in place) submitted fine.
    """
    for sel in APPLY[source]:
        loc = tab.locator(sel).first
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
            tab.goto(href, wait_until="domcontentloaded", timeout=40000)
            return "smartapply", tab
        try:
            loc.click(timeout=4000)
            tab.wait_for_timeout(3500)
        except Exception:
            continue
        if "smartapply.indeed.com" in (tab.url or ""):
            return "smartapply", tab
        for other in tab.context.pages:
            if "smartapply.indeed.com" in (other.url or ""):
                try:
                    other.bring_to_front()
                except Exception:
                    pass
                return "smartapply", other
        body = (tab.content() or "").lower()
        if "sign in" in body and "password" in body:
            return "login_required", tab
        return "in_portal", tab
    return "no_apply_control", tab


def walk_to_submit(tab, answers: dict, profile: dict) -> tuple[bool, str]:
    for _step in range(14):
        if is_blocked(tab):
            return False, "captcha"
        if confirm(tab):
            return True, "confirmed"
        st = state(tab)
        try:
            tab.wait_for_selector("form, button", timeout=12000)
        except Exception:
            pass
        n_radio, unresolved = fill_radio_groups(tab, answers)
        try:
            _fill_smartapply_step(
                root=tab, page=tab, answer_bank=answers, profile=profile,
                answers_path=str(ROOT / "logs" / "unknown_questions.json"),
                job_title="", company="",
            )
        except Exception:
            pass
        sub = visible_button(tab, SUBMIT_RE)
        if sub:
            try:
                sub[0].click(timeout=6000)
                tab.wait_for_timeout(6000)
            except Exception:
                return False, "submit_click_failed"
            return (True, "confirmed") if confirm(tab) else (False, "submit_unconfirmed")
        btn = visible_button(tab, CONTINUE_RE)
        if not btn:
            return False, f"stuck:{st['pct']}%:{'unresolved:' + unresolved[0][:50] if unresolved else 'no_button'}"
        before = (st["url"], st["pct"])
        try:
            btn[0].scroll_into_view_if_needed(timeout=3000)
            btn[0].click(timeout=6000)
            tab.wait_for_timeout(4500)
        except Exception:
            return False, "continue_click_failed"
        after = state(tab)
        if (after["url"], after["pct"]) == before:
            tab.wait_for_timeout(2500)
            btn2 = visible_button(tab, CONTINUE_RE)
            if not btn2:
                return False, f"stuck:{st['pct']}%"
            try:
                btn2[0].click(timeout=6000)
                tab.wait_for_timeout(4500)
            except Exception:
                return False, "continue_retry_failed"
            if (state(tab)["url"], state(tab)["pct"]) == before:
                return False, f"stuck:{st['pct']}%"
    return False, "max_steps"


def main() -> int:
    args = sys.argv[1:]
    source = args[args.index("--source") + 1].lower() if "--source" in args else "glassdoor"
    country = args[args.index("--country") + 1].upper() if "--country" in args else "GB"
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 5

    qpath = ROOT / "queue" / f"portal_{source}_{country.lower()}.jsonl"
    if not qpath.exists():
        print(f"no queue at {qpath}")
        return 2
    records = [json.loads(line) for line in qpath.read_text(encoding="utf-8").splitlines() if line.strip()]

    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = load_answers(str(ROOT / "answers.json"))

    counts = {"submitted": 0, "failed": 0, "skipped": 0}
    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True) as (ctx, _p):
        for rec in records[:limit]:
            if (ROOT / "STOP").exists():
                print("STOP present — halting.")
                break
            tab = None
            try:
                tab = ctx.new_page()
                tab.goto(rec["url"], wait_until="domcontentloaded", timeout=45000)
                tab.wait_for_timeout(2600)
                flow, work_page = press_apply(tab, source)
                if flow != "smartapply":
                    counts["skipped"] += 1
                    print(f"  {flow:16} {rec.get('title','')[:46]}", flush=True)
                    tab.close()
                    continue
                try:
                    work_page.wait_for_selector('input[name="names-first-name"], form input', timeout=25000)
                except Exception:
                    pass
                ok, reason = walk_to_submit(work_page, answers, profile)
                status = "submitted" if ok else "skipped"
                counts["submitted" if ok else "skipped"] += 1
                print(f"  {status:10} {rec.get('title','')[:46]}  {reason}", flush=True)
                log_application(
                    platform="indeed",
                    job_id=rec["job_id"],
                    title=rec.get("title", ""),
                    company=rec.get("company", ""),
                    url=work_page.url if ok else rec["url"],
                    status=status,
                    reason=f"{source}_smartapply:{reason}",
                    application_id="",
                    csv_path=str(ROOT / "applications.csv"),
                )
                if not ok:
                    tab.close()
            except Exception as exc:
                counts["failed"] += 1
                print(f"  error            {str(exc).splitlines()[0][:70]}", flush=True)
                if tab:
                    try:
                        tab.close()
                    except Exception:
                        pass

    print(f"\nsubmitted={counts['submitted']} skipped={counts['skipped']} failed={counts['failed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
