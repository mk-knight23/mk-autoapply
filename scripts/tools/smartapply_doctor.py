"""Instrument Indeed's SmartApply step-by-step, then dump state the moment it stalls.

Two blind fixes on this flow already failed (driving the opened tab; forcing replace
instead of append). The reference rule is explicit: after two unchanged results, stop
patching and instrument — dump fields, values, buttons, visibility, body text, iframes and
the (url, percent) tuple at the stall point.

Usage:
    .venv/bin/python scripts/tools/smartapply_doctor.py "https://uk.indeed.com/viewjob?jk=..."
    .venv/bin/python scripts/tools/smartapply_doctor.py --from-queue GB
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import Page, sync_playwright

from core.common.overlays import dismiss_cookie_consent

CDP = "http://127.0.0.1:9222"
PROGRESS_RE = re.compile(r"(\d{1,3})\s*%")
STEP_RE = re.compile(r"/form/([a-z-]+(?:-module)?)", re.I)

DUMP_JS = r"""
() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const inputs = [...document.querySelectorAll('input,select,textarea')].map(el => ({
    tag: el.tagName.toLowerCase(),
    type: el.type || '',
    name: el.name || '',
    id: el.id || '',
    value: (el.value || '').slice(0, 60),
    checked: !!el.checked,
    visible: vis(el),
    disabled: !!el.disabled,
    aria: el.getAttribute('aria-label') || '',
  }));
  const buttons = [...document.querySelectorAll('button, a[role=button], input[type=submit]')].map(el => ({
    text: (el.innerText || el.value || '').trim().slice(0, 40),
    visible: vis(el),
    disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
    testid: el.getAttribute('data-testid') || '',
  }));
  const dropdowns = [...document.querySelectorAll('[role=combobox], [aria-haspopup=listbox], .select__control')].map(el => ({
    text: (el.innerText || '').trim().slice(0, 40),
    visible: vis(el),
  }));
  const iframes = [...document.querySelectorAll('iframe')].map(f => ({
    src: (f.src || '').slice(0, 100), title: f.title || '', visible: vis(f),
  }));
  const labels = [...document.querySelectorAll('label, legend, [data-testid*=question]')]
    .map(el => (el.innerText || '').trim()).filter(Boolean).slice(0, 25);
  const recaptcha = document.querySelector('textarea[name=g-recaptcha-response], .g-recaptcha, iframe[src*=recaptcha]');
  return {
    url: location.href,
    title: document.title,
    body: (document.body ? document.body.innerText : '').slice(0, 900),
    inputs, buttons, dropdowns, iframes, labels,
    recaptcha_present: !!recaptcha,
  };
}
"""


def percent_of(body: str) -> int:
    m = PROGRESS_RE.search(body or "")
    return int(m.group(1)) if m else -1


def step_of(url: str) -> str:
    m = STEP_RE.search(url or "")
    return m.group(1) if m else "?"


def dump(page: Page, tag: str) -> dict:
    try:
        data = page.evaluate(DUMP_JS)
    except Exception as exc:
        data = {"error": str(exc)[:200]}
    data["percent"] = percent_of(data.get("body", ""))
    data["step"] = step_of(data.get("url", ""))
    print(f"\n{'='*70}\n[{tag}] step={data['step']} percent={data['percent']}\nurl={data.get('url','')[:110]}")
    print(f"title={data.get('title','')[:80]}")
    vis_in = [i for i in data.get("inputs", []) if i.get("visible")]
    print(f"\nvisible inputs ({len(vis_in)}):")
    for i in vis_in[:14]:
        print(f"   {i['tag']:6} name={i['name'][:26]:28} val={i['value'][:22]:24} checked={i['checked']}")
    vis_btn = [b for b in data.get("buttons", []) if b.get("visible")]
    print(f"\nvisible buttons ({len(vis_btn)}):")
    for b in vis_btn[:10]:
        print(f"   '{b['text'][:28]:30} disabled={b['disabled']} testid={b['testid'][:24]}")
    hidden = [b for b in data.get("buttons", []) if not b.get("visible")]
    if hidden:
        print(f"   (+{len(hidden)} hidden buttons)")
    dd = [d for d in data.get("dropdowns", []) if d.get("visible")]
    if dd:
        print(f"\nvisible dropdowns ({len(dd)}): {[d['text'][:24] for d in dd]}")
    ifs = data.get("iframes", [])
    if ifs:
        print(f"\niframes: {[(f['title'][:22], f['src'][:44]) for f in ifs[:4]]}")
    if data.get("labels"):
        print(f"\nlabels: {data['labels'][:8]}")
    if data.get("recaptcha_present"):
        print("\n** recaptcha element present **")
    print(f"\nbody: {' '.join((data.get('body') or '').split())[:380]}")
    return data


def find_continue(page: Page):
    """Primary control by visibility + enabled, never by first match."""
    for sel in ('button:has-text("Continue")', 'button:has-text("Next")',
                'button:has-text("Review")', 'button:has-text("Submit")',
                'button[type=submit]'):
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 10)):
                b = loc.nth(i)
                if not b.is_visible(timeout=500):
                    continue
                if b.get_attribute("aria-disabled") == "true" or b.is_disabled():
                    continue
                return b, (b.inner_text(timeout=800) or "").strip()
        except Exception:
            continue
    return None, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--from-queue", help="Country code, e.g. GB (queue/portal_indeed_gb.jsonl)")
    ap.add_argument("--attach", action="store_true",
                    help="Drive the SmartApply tab already open, instead of starting a new application")
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--fill", action="store_true", help="Fill fields with the real driver")
    ap.add_argument("--out", default="logs/smartapply_doctor.json")
    args = ap.parse_args()

    url = args.url
    if not url and args.from_queue:
        q = ROOT / "queue" / f"portal_indeed_{args.from_queue.lower()}.jsonl"
        for line in q.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            url = rec.get("url")
            print("job:", rec.get("title"), "@", rec.get("company"))
            break
    if not url and not args.attach:
        print("no url given (or pass --attach to drive the open SmartApply tab)")
        return 2

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP)
        ctx = browser.contexts[0]
        if args.attach:
            live = [pg for pg in ctx.pages if "smartapply" in pg.url or "indeedapply" in pg.url]
            if not live:
                print("no live SmartApply tab to attach to")
                return 3
            page = live[-1]
            print("attached to:", page.url[:100])
        else:
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(4000)
            dismiss_cookie_consent(page)

        # Click the apply control if we landed on a job page
        for sel in ('button:has-text("Apply with Indeed")', 'button:has-text("Apply now")',
                    'a:has-text("Apply with Indeed")', '#indeedApplyButton'):
            try:
                c = page.locator(sel)
                if c.count() and c.first.is_visible(timeout=800):
                    print(f"clicking apply: {sel}")
                    c.first.click()
                    page.wait_for_timeout(5000)
                    break
            except Exception:
                continue

        history = []
        for step in range(1, args.steps + 1):
            data = dump(page, f"step {step}")
            history.append({"step": data.get("step"), "percent": data.get("percent"), "url": data.get("url")})

            if "post-apply" in (data.get("url") or "") or "submitted" in (data.get("title") or "").lower():
                print("\n*** REACHED CONFIRMATION ***")
                break

            if args.fill:
                try:
                    from core.platforms.indeed.driver import _fill_smartapply_step
                    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
                    answers = json.loads((ROOT / "answers.json").read_text(encoding="utf-8"))
                    ok, reason = _fill_smartapply_step(
                        page, page, answers, profile, "logs/unknown_questions.json"
                    )
                    print(f"   [fill] ok={ok} reason={reason}")
                except Exception as exc:
                    print("   [fill] error:", str(exc)[:160])

            before = (data.get("url"), data.get("percent"))
            btn, label = find_continue(page)
            if not btn:
                print("\n!! NO VISIBLE ENABLED CONTINUE — stall here")
                dump(page, "STALL")
                break
            print(f"   clicking '{label}'")
            try:
                btn.click(timeout=4000)
            except Exception as exc:
                print("   click error:", str(exc)[:120])
            page.wait_for_timeout(3500)
            after = (page.url, percent_of(page.evaluate("() => document.body ? document.body.innerText : ''")))
            if after == before:
                print(f"\n!! STEP DID NOT ADVANCE {before} -> {after}")
                dump(page, "STALL (no advance)")
                break

        out = ROOT / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(history, indent=2), encoding="utf-8")
        print(f"\nwalk recorded -> {out}")
        # Never browser.close() on a CDP attach: it kills the shared Chrome.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
