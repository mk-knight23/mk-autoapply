"""Walk an Indeed SmartApply application to submission.

Corrects an earlier misdiagnosis: SmartApply renders several duplicate Continue
buttons, most hidden for responsive layouts. Clicking the first match does nothing and
looks exactly like a reCAPTCHA gate; clicking the visible one advances normally.

This walks the open tab: fill -> choose resume -> answer screeners -> review -> submit,
and records the outcome with evidence.

    .venv/bin/python scripts/tools/smartapply_walk.py --submit
    .venv/bin/python scripts/tools/smartapply_walk.py            # stop before submit
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.answers import load_answers
from core.common.browser import get_context
from core.platforms.indeed.driver import _fill_smartapply_step, is_blocked

SUBMIT_RE = re.compile(r"submit (your )?application|submit$|^submit", re.I)
CONTINUE_RE = re.compile(r"^(continue|next|review your application|save and continue)$", re.I)

# Indeed's screener module renders yes/no questions as radio groups with hashed names
# (q_<hash>) and the question text in a sibling element. The generic filler resolves the
# text but cannot associate it with the radios, so every one of these reads as unanswered.
RADIO_GROUPS_JS = r"""
() => {
  const groups = {};
  for (const inp of document.querySelectorAll('input[type=radio][name^="q_"]')) {
    (groups[inp.name] = groups[inp.name] || []).push(inp);
  }
  const out = [];
  for (const [name, ins] of Object.entries(groups)) {
    let node = ins[0];
    let q = '';
    for (let i = 0; i < 8 && node; i++) {
      node = node.parentElement;
      if (!node) break;
      const t = (node.innerText || '').replace(/\s+/g, ' ').trim();
      if (t.length > 12 && t.length < 400) { q = t; break; }
    }
    out.push({ name, question: q.slice(0, 180) });
  }
  return out;
}
"""

CLICK_RADIO_JS = r"""
([name, want]) => {
  // Indeed's screener radios are frequently labelled "True"/"False" rather than
  // "Yes"/"No" (name q_<md5>, id single-select-question-:rNN:-0), so a matcher that only
  // looks for yes/no silently fails and the step never advances.
  const aliases = {
    yes: ['yes', 'true', 'y'],
    no: ['no', 'false', 'n'],
  }[want] || [want];
  const ins = [...document.querySelectorAll(`input[type="radio"][name="${name}"]`)];
  for (const i of ins) {
    const lab = ((i.closest('label') || i.parentElement || {}).innerText || '').trim().toLowerCase();
    if (aliases.some(a => lab.startsWith(a))) { i.click(); return lab; }
  }
  return '';
}
"""


def answer_for(question: str, answers: dict) -> str | None:
    """Resolve a yes/no screener question from the bank plus the intent families."""
    q = re.sub(r"\s+", " ", (question or "")).strip().rstrip("*").strip()
    low = q.lower()
    hit = answers.get(q)
    if hit:
        return str(hit)
    if re.search(r"right to work|authori[sz]ed to work|legally (authori[sz]ed|eligible)|"
                 r"eligible to work|permitted to work|do you require sponsorship", low):
        return "No"
    if re.search(r"require sponsorship|sponsorship to work|work visa|work permit", low):
        return "Yes"
    if re.search(r"python|large language model|llm|machine learning|generative ai|"
                 r"gradient|nlp|data pipeline", low):
        return "Yes"
    if re.search(r"attend|office|onsite|on-site|commute|relocate", low):
        return "No"
    if re.search(r"reasonable adjustment|disability|accessible", low):
        return "No"
    for key, val in answers.items():
        if key.lower().strip().rstrip("*").strip() == low:
            return str(val)
    return None


def fill_radio_groups(page, answers: dict) -> tuple[int, list[str]]:
    """Answer every visible yes/no group. Returns (filled, unresolved questions)."""
    filled = 0
    unresolved: list[str] = []
    try:
        groups = page.evaluate(RADIO_GROUPS_JS) or []
    except Exception:
        return 0, unresolved
    for g in groups:
        name, question = g.get("name", ""), g.get("question", "")
        if not name:
            continue
        # Already answered?
        try:
            answered = page.evaluate(
                f"() => [...document.querySelectorAll('input[type=radio][name=\"{name}\"]')].some(i => i.checked)")
        except Exception:
            answered = False
        if answered:
            continue
        ans = answer_for(question, answers)
        if not ans:
            unresolved.append(question[:110])
            continue
        want = ans.strip().lower()
        want = "yes" if want.startswith("y") else ("no" if want.startswith("n") else want)
        try:
            got = page.evaluate(CLICK_RADIO_JS, [name, want])
        except Exception:
            got = ""
        if got:
            filled += 1
        else:
            unresolved.append(question[:110])
    return filled, unresolved


def visible_button(page, pattern):
    """Return the first *visible* button matching pattern.

    Never take `.first` — SmartApply ships one button per responsive breakpoint and most
    are hidden. This single detail is what made the flow look reCAPTCHA-gated.
    """
    btns = page.locator("button")
    try:
        total = btns.count()
    except Exception:
        return None
    for i in range(total):
        b = btns.nth(i)
        try:
            if not b.is_visible(timeout=600):
                continue
            txt = (b.inner_text(timeout=600) or "").strip()
        except Exception:
            continue
        if pattern.search(txt):
            return b, txt
    return None


def state(page) -> dict:
    return page.evaluate("""() => ({
      url: location.href,
      pct: (document.body.innerText.match(/(\\d+)%/) || ['',''])[1],
      text: (document.body.innerText || '').replace(/\\s+/g,' ').slice(0, 200)
    })""")


def confirm(page) -> bool:
    """Submission evidence: the post-apply page, its title, or confirmation copy."""
    url = (page.url or "").lower()
    if "post-apply" in url:
        return True
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    if "has been submitted" in title or "application submitted" in title:
        return True
    body = (page.inner_text("body") or "").lower()
    return any(k in body for k in (
        "your application has been submitted", "application submitted",
        "successfully submitted", "application was submitted",
    ))


def main() -> int:
    do_submit = "--submit" in sys.argv
    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = load_answers(str(ROOT / "answers.json"))

    with get_context(profile_dir=str(ROOT / "user_data"), headless=False, keep_open=True) as (ctx, _p):
        tab = next((p for p in ctx.pages if "smartapply.indeed.com" in (p.url or "")), None)
        if not tab:
            print("no SmartApply tab open")
            return 2

        for step in range(1, 13):
            if is_blocked(tab):
                print("BLOCKED: captcha/challenge — stopping.")
                return 1
            st = state(tab)
            print(f"[step {step}] {st['pct']}% {st['url'].split('/')[-1][:40]}", flush=True)

            if confirm(tab):
                print("CONFIRMED SUBMITTED")
                return 0

            submit = visible_button(tab, SUBMIT_RE)
            if submit and do_submit:
                print(f"  pressing submit: {submit[1]!r}", flush=True)
                submit[0].click(timeout=6000)
                tab.wait_for_timeout(6000)
                print("  confirmed:", confirm(tab), "| url:", tab.url.split('/')[-1][:50])
                return 0 if confirm(tab) else 1

            try:
                n_radio, unresolved = fill_radio_groups(tab, answers)
                if n_radio:
                    print(f"  radios answered: {n_radio}", flush=True)
                if unresolved:
                    print(f"  unresolved: {unresolved[0][:80]}", flush=True)
                ok, reason = _fill_smartapply_step(
                    root=tab, page=tab, answer_bank=answers, profile=profile,
                    answers_path=str(ROOT / "logs" / "unknown_questions.json"),
                    job_title="", company="",
                )
                if reason:
                    print(f"  fill: {reason[:90]}", flush=True)
            except Exception as exc:
                print(f"  fill error: {str(exc).splitlines()[0][:80]}", flush=True)

            btn = visible_button(tab, CONTINUE_RE)
            if not btn:
                print("  no visible continue/submit — stopping")
                return 1
            print(f"  pressing {btn[1]!r}", flush=True)
            before = st["url"]
            btn[0].scroll_into_view_if_needed(timeout=3000)
            btn[0].click(timeout=6000)
            tab.wait_for_timeout(5000)
            after = state(tab)
            if after["url"] == before and after["pct"] == st["pct"]:
                # One retry: the button may have been mid-render.
                tab.wait_for_timeout(2500)
                btn2 = visible_button(tab, CONTINUE_RE)
                if btn2:
                    btn2[0].click(timeout=6000)
                    tab.wait_for_timeout(5000)
                    after = state(tab)
                if after["url"] == before and after["pct"] == st["pct"]:
                    print("  step did not advance — stopping")
                    return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
