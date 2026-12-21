"""Apply through Glassdoor / SimplyHired listings via the Indeed engine.

`run.py --platform glassdoor` is discovery-only by design (it predates proof that Indeed
Apply can be driven). This tool consumes those queues and actually submits, using the
shared handoff driver, with the same dedupe and ledger rules as every other platform.

    .venv/bin/python scripts/tools/portal_batch.py glassdoor GB --send --target 29
    .venv/bin/python scripts/tools/portal_batch.py simplyhired US --send --target 20
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright

from core.common import company_guard
from core.common.logger import log_application
from core.platforms.portal_handoff import apply_via_portal


def load_done() -> set[str]:
    """Job ids already submitted for these portals, from the ledger."""
    done: set[str] = set()
    p = ROOT / "applications.csv"
    if not p.exists():
        return done
    with p.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if (row.get("status") or "").lower() == "submitted":
                done.add(str(row.get("job_id") or ""))
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("portal", choices=["glassdoor", "simplyhired"])
    ap.add_argument("country")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--never-skip", action="store_true",
                    help="fill required free-text with a declined-answer marker (N/A), never a fact")
    ap.add_argument("--target", type=int, default=25)
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()

    cc = args.country.lower()
    q = ROOT / "queue" / f"portal_{args.portal}_{cc}.jsonl"
    if not q.exists():
        print(f"no queue {q}")
        return 2
    records = [json.loads(line) for line in q.read_text(encoding="utf-8").splitlines() if line.strip()]
    done = load_done()
    pending = [r for r in records if str(r.get("job_id") or "") not in done][: args.limit]
    print(f"{args.portal}/{cc}: {len(records)} queued, {len(done)} known submitted, "
          f"{len(pending)} pending (target {args.target}, send={args.send})")

    profile = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    answers = json.loads((ROOT / "answers.json").read_text(encoding="utf-8"))

    counts = {"submitted": 0, "skipped": 0, "failed": 0, "awaiting": 0}
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        ctx = browser.contexts[0]
        for rec in pending:
            if counts["submitted"] >= args.target:
                break
            url = rec.get("url") or ""
            title = rec.get("title") or ""
            company = rec.get("company") or ""
            _gate = company_guard.claim_for_application(
                company, csv_path=str(ROOT / "applications.csv"), owner=f"{args.portal}-batch",
                title=title, url=url, job_id=str(rec.get("job_id") or url), platform=args.portal,
            )
            if _gate:
                counts["skipped"] += 1
                log_application(
                    platform=args.portal, job_id=str(rec.get("job_id") or url), title=title,
                    company=company, url=url, status="skipped", reason=_gate,
                    csv_path=str(ROOT / "applications.csv"),
                )
                print(f"[{args.portal.upper()} skip] {title[:50]} @ {company[:20]} ({_gate})", flush=True)
                continue
            page = ctx.new_page()
            try:
                res = apply_via_portal(
                    page, url, args.portal, answers, profile,
                    send=args.send, assisted=False,
                    answers_path=str(ROOT / "logs/unknown_questions.json"),
                    never_skip=args.never_skip,
                )
            except Exception as exc:
                res = {"status": "failed", "reason": f"exception:{str(exc)[:60]}"}

            status = res.get("status", "failed")
            reason = res.get("reason", "")
            if status == "submitted":
                counts["submitted"] += 1
            elif status == "awaiting_submit":
                counts["awaiting"] += 1
            elif status == "skipped":
                counts["skipped"] += 1
            else:
                counts["failed"] += 1

            print(f"[{args.portal.upper()} sent={counts['submitted']}/{args.target} "
                  f"skip={counts['skipped']} fail={counts['failed']}] {status}: {title[:52]} @ {company[:20]}"
                  f" ({reason[:44]})", flush=True)

            log_application(
                platform=args.portal,
                job_id=str(rec.get("job_id") or url),
                title=title,
                company=company,
                url=url,
                status=status,
                reason=reason,
                application_id=str(res.get("application_id") or ""),
                csv_path=str(ROOT / "applications.csv"),
            )
            if status != "submitted":
                company_guard.release_company(company, csv_path=str(ROOT / "applications.csv"),
                                              title=title, url=url, job_id=str(rec.get("job_id") or url))
            if status == "blocked" and "rate" in reason:
                print("\n!! rate limited by Indeed — stopping this batch (all three portals share it)")
                break
            if status != "awaiting_submit":
                # Submitted tabs were never closed, so a 24-application run left 24 tabs
                # and the next CDP attach timed out. Only assisted mode needs them kept.
                try:
                    page.close()
                except Exception:
                    pass
        # never browser.close() on a CDP attach
    print("\nSummary:", counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
