"""ATS form doctor — inspect a live application form without submitting.

Answers one question for any Greenhouse / Lever / Ashby posting: *what would
block this submission?* It opens the form, runs the real filler, then reports
every visible field with its resolved answer, flagging anything required that
the answer bank cannot satisfy.

This replaces five one-off probe scripts that accumulated during the December
debugging session. Use it before blaming the driver.

Usage:
    .venv/bin/python scripts/ats_doctor.py <job-url>
    .venv/bin/python scripts/ats_doctor.py            # first unused queue item
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.answers import load_answers
from core.common.browser import get_context
from core.common.form_filler import extract_field_label, fill_form_fields, resolve_field_answer


def first_queue_url() -> str:
    """First ATS overflow entry, so the tool works with no arguments."""
    queue = ROOT / "queue" / "ats_overflow.jsonl"
    if not queue.exists():
        return ""
    for line in queue.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        url = str(row.get("url") or "").strip()
        if url:
            return url
    return ""


def read_value(el, tag: str) -> str:
    """Read a field's effective value.

    react-select keeps the chosen label in `.select__single-value`; the inner
    input's value stays empty. Reading the input reports a false "unfilled",
    which wasted an afternoon.
    """
    try:
        if tag != "select" and (el.get_attribute("role") or "") == "combobox":
            return str(el.evaluate("el => (el.closest('.select__control')?.innerText || '').trim()") or "")
        return str(el.input_value() or "").strip()
    except Exception:
        return ""


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else first_queue_url()
    if not url:
        print("No URL given and the overflow queue is empty.")
        return 2

    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = load_answers(str(ROOT / "answers.json"))

    print(f"job: {url}\n")
    with get_context(profile_dir=str(ROOT / "user_data"), new_tab=True) as (_ctx, page):
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)

        ok, filled, reason = fill_form_fields(page, page, answers, profile, job_title="AI Engineer")
        print(f"fill_form_fields -> ok={ok} filled={filled} reason={reason or '-'}\n")

        rows = []
        for selector in ("input[type=text]", "input[type=email]", "input[type=tel]", "textarea", "select"):
            loc = page.locator(selector)
            for i in range(min(loc.count(), 60)):
                el = loc.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    label = (extract_field_label(page, el) or "").strip()
                    if not label:
                        continue
                    value = read_value(el, selector)
                    required = (
                        el.get_attribute("required") is not None
                        or el.get_attribute("aria-required") == "true"
                        or "*" in label
                    )
                    engine = resolve_field_answer(label, answers, profile) or ""
                    rows.append((label[:68], value[:34], bool(required), (engine or "")[:26]))
                except Exception:
                    continue

        print(f"{'FIELD':70} {'VALUE':36} {'REQ':4} {'ENGINE'}")
        print("-" * 136)
        blockers = 0
        for label, value, required, engine in rows:
            mark = ""
            if required and not value:
                mark = "  <-- BLOCKS"
                blockers += 1
            print(f"{label:70} {value:36} {'yes' if required else '-':4} {engine}{mark}")

        print(f"\nrequired fields still empty: {blockers}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
