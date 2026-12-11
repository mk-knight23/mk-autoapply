"""Inspect Indeed SmartApply: open a job, click "Apply with Indeed", dump the form.

Read-only. Never submits. Use when the driver reports `modal_incomplete_after_submit`
or any step of the SmartApply walk stops advancing.

Usage:
    .venv/bin/python scripts/inspect_smartapply.py <viewjob-url-or-jk>
    .venv/bin/python scripts/inspect_smartapply.py --search   # first easily-apply job
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.browser import get_context

DUMP = r"""
() => {
  const vis = el => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const txt = el => (el.innerText || el.value || '').replace(/\s+/g, ' ').trim().slice(0, 90);
  const root = document.querySelector('iframe[src*="smartapply"]') ? 'iframe' : 'document';
  const q = sel => [...document.querySelectorAll(sel)].filter(vis);

  return {
    root,
    url: location.href,
    title: document.title,
    iframes: [...document.querySelectorAll('iframe')].map(f => f.src).slice(0, 5),
    buttons: q('button, a[role="button"], [role="button"]').map(b => ({
      testid: b.getAttribute('data-testid') || '',
      text: txt(b),
    })).slice(0, 40),
    inputs: q('input, textarea, select').map(i => ({
      tag: i.tagName.toLowerCase(),
      type: i.getAttribute('type') || '',
      name: i.getAttribute('name') || '',
      id: i.id || '',
      aria: i.getAttribute('aria-label') || '',
      placeholder: i.getAttribute('placeholder') || '',
      required: i.hasAttribute('required') || i.getAttribute('aria-required') === 'true',
      value: (i.value || '').slice(0, 40),
    })).slice(0, 50),
    legends: q('legend, [role="radiogroup"]').map(l => ({
      tag: l.tagName.toLowerCase(),
      text: txt(l),
    })).slice(0, 20),
    radios: q('[role="radio"], input[type=radio]').map(r => ({
      label: txt(r.closest('label') || r.parentElement),
      checked: r.getAttribute('aria-checked') || r.checked || false,
    })).slice(0, 20),
    bodyText: (document.body.innerText || '').replace(/\s+/g, ' ').slice(0, 700),
    shadowHosts: [...document.querySelectorAll('*')]
      .filter(e => e.shadowRoot)
      .map(e => ({
        tag: e.tagName.toLowerCase(),
        cls: String(e.className || '').slice(0, 40),
        inputs: e.shadowRoot.querySelectorAll('input, select, textarea').length,
        text: (e.shadowRoot.textContent || '').replace(/\s+/g, ' ').slice(0, 160),
      })).slice(0, 10),
    counts: {
      inputs: document.querySelectorAll('input').length,
      selects: document.querySelectorAll('select').length,
      buttons: document.querySelectorAll('button').length,
      divs: document.querySelectorAll('div').length,
      iframes: document.querySelectorAll('iframe').length,
    },
    countryWidgets: [...document.querySelectorAll(
      '[aria-label*="ountry" i], [class*="select__control"], [class*="select__"], [id*="country" i], [name*="country" i]'
    )].slice(0, 8).map(e => ({
      tag: e.tagName.toLowerCase(),
      role: e.getAttribute('role') || '',
      id: e.id || '',
      name: e.getAttribute('name') || '',
      cls: String(e.className || '').slice(0, 60),
      text: (e.innerText || '').replace(/\s+/g, ' ').slice(0, 40),
    })),
    frameDump: [...document.querySelectorAll('iframe')].map(f => {
      try {
        const d = f.contentDocument;
        if (!d) return { src: (f.src || '').slice(0, 80), crossOrigin: true };
        const fields = [...d.querySelectorAll('input, select, textarea')];
        return {
          src: (f.src || '').slice(0, 80),
          id: f.id || '',
          text: (d.body?.innerText || '').replace(/\s+/g, ' ').slice(0, 300),
          fields: fields.map(el => ({
            tag: el.tagName.toLowerCase(),
            type: el.getAttribute('type') || '',
            name: el.getAttribute('name') || '',
            aria: el.getAttribute('aria-label') || '',
            ph: el.getAttribute('placeholder') || '',
            value: (el.value || '').slice(0, 30),
          })).slice(0, 25),
          buttons: [...d.querySelectorAll('button')].map(b =>
            (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40)
          ).filter(Boolean).slice(0, 15),
        };
      } catch (e) {
        return { src: (f.src || '').slice(0, 80), err: String(e).slice(0, 80) };
      }
    }),
  };
}
"""


def main() -> int:
    target = sys.argv[1] if len(sys.argv) > 1 else "--search"
    try_mode = "--try" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--try")]
    if args:
        target = args[0]
    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True,
                     tab_domain="indeed.com", new_tab=True) as (_ctx, page):
        if target == "--search":
            page.goto("https://www.indeed.com/jobs?q=AI+Engineer&l=Remote&sc=0kf%3Aattr%28DSQF7%29%3B&fromage=14",
                      wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            cards = page.locator("[data-jk]")
            print(f"cards: {cards.count()}")
            href = ""
            for i in range(min(cards.count(), 25)):
                cards.nth(i).click(timeout=5000)
                page.wait_for_timeout(1200)
                btn = page.locator('[data-testid="viewjob-indeed-apply"]').first
                if btn.count() > 0:
                    href = (btn.get_attribute("href") or "").strip()
                    if href:
                        print(f"found smartapply at card {i}")
                        break
            if not href:
                print("no 'Apply with Indeed' job found in the first 25 cards")
                return 2
            print(f"smartapply: {href[:140]}")
            page.goto(href, wait_until="domcontentloaded", timeout=30000)
        else:
            url = target if target.startswith("http") else f"https://www.indeed.com/viewjob?jk={target}"
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            btn = page.locator('[data-testid="viewjob-indeed-apply"], a:has-text("Apply with Indeed")').first
            if btn.count() > 0:
                href = (btn.get_attribute("href") or "").strip()
                if href:
                    print(f"smartapply: {href[:140]}")
                    page.goto(href, wait_until="domcontentloaded", timeout=30000)

        page.wait_for_timeout(15000)
        info = page.evaluate(DUMP)
        print(json.dumps(info, indent=2)[:9000])

        if try_mode:
            import json as _json
            from core.common.answers import load_answers
            from core.platforms.indeed.driver import _fill_smartapply_step

            profile = _json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
            answers = load_answers(str(ROOT / "answers.json"))
            ok, reason = _fill_smartapply_step(
                root=page, page=page, answer_bank=answers, profile=profile,
                answers_path=str(ROOT / "logs" / "unknown_questions.json"),
                job_title="AI Engineer", company="",
            )
            print(f"\nFILL -> ok={ok} reason={reason or '-'}")
            after = page.evaluate(r"""
            () => ({
              url: location.href,
              values: [...document.querySelectorAll('input, textarea')].map(i => ({
                name: i.getAttribute('name') || i.id, val: (i.value||'').slice(0,30),
                invalid: i.getAttribute('aria-invalid') || '',
              })).slice(0, 15),
              buttons: [...document.querySelectorAll('button')].map(b => ({
                txt: (b.innerText||'').trim().slice(0,30),
                disabled: b.disabled || b.getAttribute('aria-disabled') === 'true',
              })).filter(b => b.txt).slice(0, 12),
              errors: [...document.querySelectorAll('[role="alert"], .error, [id*="error" i]')]
                        .map(e => (e.innerText||'').trim().slice(0,80)).filter(Boolean).slice(0,6),
            })
            """)
            print(json.dumps(after, indent=2)[:2500])

            # Click each visible Continue and report whether the module changes.
            btns = page.locator('button:has-text("Continue")')
            clicked = 0
            page.wait_for_timeout(9000)
            for i in range(btns.count()):
                b = btns.nth(i)
                try:
                    if b.is_visible():
                        b.click(timeout=4000)
                        clicked += 1
                        page.wait_for_timeout(9000)
                        if "contact-info-module" not in page.url:
                            break
                except Exception:
                    continue
            if "contact-info-module" in page.url:
                try:
                    ph = page.locator('input[name="phone"]').first
                    ph.click(timeout=3000)
                    ph.press("Enter")
                    clicked += 100
                    page.wait_for_timeout(9000)
                except Exception as exc:
                    print(f"enter failed: {exc}")
            page.wait_for_timeout(3000)
            print(f"\nCLICKED continue={clicked}")
            print(json.dumps(page.evaluate(r"""
            () => ({
              url: location.href,
              heading: (document.querySelector('h1,h2')?.innerText || '').slice(0, 120),
              inputs: [...document.querySelectorAll('input,select,textarea')]
                        .map(i => i.getAttribute('name') || i.id).slice(0, 15),
              invalid: [...document.querySelectorAll('[aria-invalid="true"]')].map(i => ({
                name: i.getAttribute('name') || i.id,
                msg: (i.closest('div')?.innerText || '').replace(/\s+/g,' ').slice(0,110),
              })),
              alerts: [...document.querySelectorAll('[role="alert"], [aria-live]')]
                        .map(e => (e.innerText || '').replace(/\s+/g,' ').trim()).filter(Boolean).slice(0, 5),
              recaptcha: !!document.querySelector('.g-recaptcha, iframe[src*="recaptcha"]'),
              text: (document.body.innerText || '').replace(/\s+/g,' ').slice(0, 500),
            })
            """), indent=2)[:1800])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
