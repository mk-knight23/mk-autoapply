"""Indeed SmartApply co-pilot: fill each step, let the human click the transition.

Indeed gates step transitions behind a reCAPTCHA token that a synthetic click does not
produce (verified 2026-12-10: Continue re-renders, progress stays at 14%, no validation
errors, `g-recaptcha-response` empty). So the engine cannot advance the form — but it can
make each step instant for the person who can.

Run this while you work in the open SmartApply tab. Every time you click Continue or
Submit and the next module paints, this fills it within a few seconds. It never clicks
Continue, never clicks Submit, and never touches a CAPTCHA.

    .venv/bin/python scripts/indeed_assist.py            # watch until Ctrl-C / STOP file
    .venv/bin/python scripts/indeed_assist.py --once     # single pass, then exit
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

SIGNATURE_JS = r"""
() => {
  const vis = el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const fields = [...document.querySelectorAll('input, textarea, select')].filter(vis);
  const empty = fields.filter(el => !(el.value || '').trim()).length;
  return {
    fields: fields.length,
    empty,
    hasSubmit: [...document.querySelectorAll('button')]
      .some(b => /submit|apply$/i.test((b.innerText || '').trim())),
  };
}
"""


def fill_page(page, answers: dict, profile: dict) -> None:
    if not (page.url or "").startswith("https://smartapply.indeed.com"):
        return
    if is_blocked(page):
        print("[assist] challenge detected — hands off.", flush=True)
        return
    sig = page.evaluate(SIGNATURE_JS)
    if not sig.get("fields"):
        return
    ok, reason = _fill_smartapply_step(
        root=page,
        page=page,
        answer_bank=answers,
        profile=profile,
        answers_path=str(ROOT / "logs" / "unknown_questions.json"),
        job_title=str(page.title() or ""),
        company="",
    )
    stage = "review" if sig.get("hasSubmit") else "step"
    print(
        f"[assist] {stage} fields={sig['fields']} empty={sig['empty']} "
        f"-> filled_ok={ok}{(' (' + reason + ')') if reason else ''}",
        flush=True,
    )


def main() -> int:
    once = "--once" in sys.argv
    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = load_answers(str(ROOT / "answers.json"))

    print("Indeed co-pilot running. Click Continue in the SmartApply tab; this fills each step.",
          flush=True)
    seen: dict[str, int] = {}
    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True) as (ctx, _page):
        while True:
            if (ROOT / "STOP").exists():
                print("[assist] STOP file present — exiting.", flush=True)
                return 0
            try:
                targets = [p for p in ctx.pages if "smartapply.indeed.com" in (p.url or "")]
            except Exception:
                targets = []
            if not targets:
                print("[assist] no SmartApply tab open — open one and it will be picked up.", flush=True)
            for page in targets:
                try:
                    key = page.url
                    sig = page.evaluate(SIGNATURE_JS)
                    fingerprint = int(sig.get("empty") or 0)
                    if seen.get(key) == fingerprint and fingerprint == 0:
                        continue
                    fill_page(page, answers, profile)
                    seen[key] = fingerprint
                except Exception as exc:
                    msg = str(exc)
                    if "Execution context was destroyed" in msg or "navigat" in msg.lower():
                        continue
                    print(f"[assist] {msg[:120]}", flush=True)
            if once:
                return 0
            time.sleep(4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
