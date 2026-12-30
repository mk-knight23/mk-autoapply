"""One real Glassdoor or SimplyHired submission through the Indeed engine.

Both portals route into Indeed Apply, so this exercises the real handoff rather than
simulating it: open the listing, click its apply control, follow the tab it opens, and
let the Indeed driver finish the wizard.

    .venv/bin/python scripts/tools/portal_single_test.py glassdoor GB 0
    .venv/bin/python scripts/tools/portal_single_test.py simplyhired US 0
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright

from core.common.logger import log_application
from core.common.pause import is_paused
from core.platforms.portal_handoff import apply_via_portal


def main() -> int:
    portal = sys.argv[1] if len(sys.argv) > 1 else "glassdoor"
    cc = (sys.argv[2] if len(sys.argv) > 2 else "GB").lower()
    idx = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    send = "--send" in sys.argv
    if is_paused(ROOT / "STOP", ROOT):
        print("STOP or PAUSE active — refusing portal_single_test.py execution", file=sys.stderr)
        return 2

    q = ROOT / "queue" / f"portal_{portal}_{cc}.jsonl"
    if not q.exists():
        print(f"no queue {q}")
        return 2
    rec = json.loads(q.read_text(encoding="utf-8").splitlines()[idx])
    url, title, company = rec["url"], rec.get("title", ""), rec.get("company", "")
    print(f"{portal} {cc} #{idx}: {title} @ {company}\n{url}\nsend={send}\n")

    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = json.loads((ROOT / "answers.json").read_text(encoding="utf-8"))

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        page = browser.contexts[0].new_page()
        try:
            res = apply_via_portal(
                page, url, portal, answers, profile,
                send=send, assisted=False,
                answers_path=str(ROOT / "logs/unknown_questions.json"),
            )
        except Exception as exc:
            res = {"status": "failed", "reason": f"exception: {str(exc)[:120]}"}

    print("RESULT:", json.dumps(res, indent=2))
    status = res.get("status", "failed")
    if status == "ready":  # dry run reached submit-ready; not an application record
        status = "dry_run"
    log_application(
        platform=portal,
        job_id=rec.get("job_id", url),
        title=title,
        company=company,
        url=url,
        status=status,
        reason=res.get("reason", ""),
        application_id=str(res.get("application_id") or ""),
        csv_path=str(ROOT / "applications.csv"),
    )
    print("ledger row written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
