"""Offline campaign reconciliation calculator from ledger CSV and optional Handler evidence."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from typing import Any

from core.common.company_guard import canonical_url, is_block_reason, normalize_company
from core.common.lifecycle import is_ambiguous_outcome


def reconcile_campaign(
    ledger_rows: list[dict[str, Any]],
    evidence_events: list[dict[str, Any]] | None = None,
    *,
    window_label: str = "unspecified",
) -> dict[str, Any]:
    """Compute separate, non-double-counted funnel metrics without hardcoded totals."""
    events_total = len(ledger_rows)
    by_status: Counter[str] = Counter()
    by_skip_reason: Counter[str] = Counter()
    unique_jobs: set[str] = set()
    eligible_companies: set[str] = set()
    confirmed_companies: set[str] = set()
    confirmed_by_channel: Counter[str] = Counter()
    unresolved: list[dict[str, str]] = []
    handoffs = 0
    attempts = 0
    prior_history_skips = 0
    pre_click_skips = 0

    for row in ledger_rows:
        status = str(row.get("status") or "").strip().lower()
        reason = str(row.get("reason") or "").strip().lower()
        platform = str(row.get("platform") or "").strip().lower() or "unknown"
        company = str(row.get("company") or "").strip()
        comp_key = normalize_company(company)
        url_key = canonical_url(str(row.get("url") or ""))
        job_key = url_key or f"{platform}:{row.get('job_id') or ''}"
        if job_key:
            unique_jobs.add(job_key)
        by_status[status] += 1

        if status == "skipped":
            by_skip_reason[reason or "unspecified"] += 1
            if is_block_reason(reason) or "already_applied" in reason:
                prior_history_skips += 1
            else:
                pre_click_skips += 1
        elif status == "awaiting_submit":
            handoffs += 1
        elif status == "submitted":
            attempts += 1
            if comp_key:
                eligible_companies.add(comp_key)
                if comp_key not in confirmed_companies:
                    confirmed_companies.add(comp_key)
                    confirmed_by_channel[platform] += 1
        elif status in {"submission_unknown", "unknown_result_after_submit", "needs_review"} or is_ambiguous_outcome(status, reason):
            attempts += 1
            unresolved.append({"company": company, "platform": platform, "status": status, "reason": reason})
        elif status == "failed":
            attempts += 1
            if comp_key:
                eligible_companies.add(comp_key)

    human_replies = 0
    confirmed_interviews = 0
    for ev in (evidence_events or []):
        if ev.get("decision") != "matched":
            continue
        kind = str(ev.get("kind") or "")
        if kind == "recruiter_reply":
            human_replies += 1
        elif kind == "interview":
            confirmed_interviews += 1

    confirmed_total = sum(confirmed_by_channel.values())
    return {
        "window": window_label,
        "events_total": events_total,
        "unique_discovered_jobs": len(unique_jobs),
        "eligible_companies": len(eligible_companies),
        "prior_history_skips": prior_history_skips,
        "pre_click_skips": pre_click_skips,
        "handoffs": handoffs,
        "attempts": attempts,
        "confirmed_submissions": confirmed_total,
        "confirmed_by_channel": dict(confirmed_by_channel),
        "unresolved_outcomes": len(unresolved),
        "unresolved_items": unresolved,
        "human_replies": human_replies,
        "confirmed_interviews": confirmed_interviews,
        "denominator_confirmed_30d": confirmed_total,
        "by_status": dict(by_status),
        "top_skip_reasons": dict(by_skip_reason.most_common(10)),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ledger_csv", type=Path)
    ap.add_argument("--evidence", type=Path, default=None)
    ap.add_argument("--window", default="custom")
    args = ap.parse_args()
    with args.ledger_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    events = None
    if args.evidence:
        events = json.loads(args.evidence.read_text(encoding="utf-8")).get("timeline", [])
    print(json.dumps(reconcile_campaign(rows, events, window_label=args.window), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
