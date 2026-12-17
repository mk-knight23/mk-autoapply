"""500-per-platform milestone accounting from the real ledger (applications.csv).

Only confirmed submissions count: a row with ``status == "submitted"`` (unique per
platform job key). Skips, failures, dry runs, redirects and unknown outcomes never count.

Ledger platforms map to the nine milestone platforms:

  * ``ats`` rows are attributed by destination URL → greenhouse / lever / ashby (or the
    actual ATS name when it is another one, e.g. workable);
  * ``mygreenhouse`` (my.greenhouse.io job board) counts toward **greenhouse**;
  * discovery-only platforms (hiringcafe, googlejobs) attribute a confirmed submission
    to the platform where it was submitted; their discovery counts are reported
    separately and never added to the confirmed totals.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

TARGET_PER_PLATFORM = 500

MILESTONE_PLATFORMS = (
    "wellfound",
    "indeed",
    "ziprecruiter",
    "simplyhired",
    "hiringcafe",
    "googlejobs",
    "greenhouse",
    "lever",
    "ashby",
)

DISCOVERY_ONLY = {"hiringcafe", "googlejobs"}

# Reason prefixes that mean duplicate protection fired (not a lost opportunity).
DUPLICATE_REASON_PREFIXES = (
    "requisition_already_applied",
    "requisition_in_progress",
    "company_already_applied",
    "company_in_progress",
    "already_applied",
)


def classify_ats(url: str) -> str:
    """Classify an external job URL into greenhouse / lever / ashby / other ATS."""
    low = (url or "").lower()
    if "greenhouse.io" in low or "gh_jid=" in low or "grnh.se" in low:
        return "greenhouse"
    if "lever.co" in low:
        return "lever"
    if "ashbyhq.com" in low:
        return "ashby"
    for name in ("workable", "teamtailor", "breezy", "smartrecruiters", "bamboohr"):
        if name in low:
            return name
    return "other"


def milestone_platform(row: dict[str, str]) -> str:
    """Map a ledger row to its milestone platform."""
    platform = (row.get("platform") or "").strip().lower()
    if platform == "mygreenhouse":
        return "greenhouse"
    if platform == "ats":
        return classify_ats(row.get("url") or "")
    return platform


def _unique_key(row: dict[str, str]) -> str:
    job_id = (row.get("job_id") or "").strip()
    if job_id:
        return job_id
    return f"{(row.get('title') or '').strip().lower()}|{(row.get('company') or '').strip().lower()}"


def summarize(
    rows: list[dict[str, str]],
    target: int = TARGET_PER_PLATFORM,
    today: str | None = None,
) -> dict:
    """Compute per-platform milestone stats from ledger rows (pure)."""
    today_d = date.fromisoformat(today) if today else date.today()
    today_s = today_d.isoformat()
    week_start = (today_d - timedelta(days=6)).isoformat()

    stats: dict[str, dict] = {}
    for p in MILESTONE_PLATFORMS:
        stats[p] = {
            "platform": p,
            "target": target,
            "confirmed_total": 0,
            "confirmed_today": 0,
            "confirmed_week": 0,
            "remaining": target,
            "pct": 0.0,
            "discovered": 0,
            "pending": 0,
            "duplicates_prevented": 0,
            "failed": 0,
            "recoverable_failures": 0,
            "skipped": 0,
            "last_submitted_at": "",
            "last_execution_at": "",
            "main_failure_reason": "",
            "discovery_only": p in DISCOVERY_ONLY,
        }

    confirmed_keys: dict[str, set[str]] = defaultdict(set)
    failure_reasons: dict[str, Counter] = defaultdict(Counter)
    recoverable_markers = ("unanswered_required_question", "custom_modal_fields", "timeout", "form_fill_error",
                           "modal_incomplete", "no_submit_button", "nav", "exception", "TargetClosed")
    other_platforms: dict[str, int] = defaultdict(int)

    for row in rows:
        plat = milestone_platform(row)
        status = (row.get("status") or "").strip().lower()
        reason = (row.get("reason") or "").strip()
        reason_low = reason.lower()
        ts = (row.get("timestamp") or "").strip()
        day = ts[:10]
        if plat not in stats:
            if status == "submitted":
                other_platforms[plat] += 1
            continue
        s = stats[plat]
        if ts:
            if not s["last_execution_at"] or ts > s["last_execution_at"]:
                s["last_execution_at"] = ts
        if status == "submitted":
            key = _unique_key(row)
            if key in confirmed_keys[plat]:
                continue  # duplicate ledger row for the same job — never double-count
            confirmed_keys[plat].add(key)
            s["confirmed_total"] += 1
            if day == today_s:
                s["confirmed_today"] += 1
            if week_start <= day <= today_s:
                s["confirmed_week"] += 1
            if ts > s["last_submitted_at"]:
                s["last_submitted_at"] = ts
        elif status == "dry_run":
            continue
        elif status == "skipped":
            s["skipped"] += 1
            if any(reason_low.startswith(p) for p in DUPLICATE_REASON_PREFIXES):
                s["duplicates_prevented"] += 1
            elif reason_low.startswith("unanswered_required_question") or "modal_incomplete" in reason_low:
                s["pending"] += 1
                failure_reasons[plat][reason.split(":")[0][:60]] += 1
            else:
                failure_reasons[plat][reason.split(":")[0][:60]] += 1
        elif status in ("failed", "blocked", "submission_unknown", "needs_review"):
            s["failed"] += 1
            if any(m.lower() in reason_low for m in recoverable_markers):
                s["recoverable_failures"] += 1
            failure_reasons[plat][reason.split(":")[0][:60]] += 1

    for plat, s in stats.items():
        s["remaining"] = max(s["target"] - s["confirmed_total"], 0)
        s["pct"] = round(min(100.0, 100.0 * s["confirmed_total"] / s["target"]), 1) if s["target"] else 0.0
        if s["confirmed_total"] >= s["target"]:
            s["milestone_status"] = "Target Achieved"
        elif s["confirmed_total"] > 0 or s["skipped"] or s["failed"]:
            s["milestone_status"] = "In Progress"
        else:
            s["milestone_status"] = "Not Started"
        top = failure_reasons[plat].most_common(1)
        s["main_failure_reason"] = f"{top[0][0]} ({top[0][1]})" if top else ""

    total_confirmed = sum(s["confirmed_total"] for s in stats.values())
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "target_per_platform": target,
        "overall_target": target * len(MILESTONE_PLATFORMS),
        "confirmed_total": total_confirmed,
        "confirmed_today": sum(s["confirmed_today"] for s in stats.values()),
        "rows_scanned": len(rows),
        "platforms": stats,
        "other_platforms_submitted": dict(other_platforms),
    }


def load_ledger(csv_path: str | Path = "applications.csv") -> list[dict[str, str]]:
    path = Path(csv_path)
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def render_markdown(report: dict) -> str:
    lines = [
        f"# Milestone report — {report['generated_at']}",
        "",
        f"Target: **{report['target_per_platform']}** confirmed per platform "
        f"(overall {report['overall_target']}). Confirmed total: **{report['confirmed_total']}** "
        f"(today {report['confirmed_today']}).",
        "",
        "| Platform | Target | Confirmed | Remaining | % | Today | Week | Dups prevented | Pending | Failed | Status | Operational | Main reason | Last success |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|---|",
    ]
    for name in MILESTONE_PLATFORMS:
        s = report["platforms"].get(name)
        if not s:
            continue
        lines.append(
            f"| {name} | {s['target']} | {s['confirmed_total']} | {s['remaining']} | {s['pct']}% | "
            f"{s['confirmed_today']} | {s['confirmed_week']} | {s['duplicates_prevented']} | {s['pending']} | "
            f"{s['failed']} | {s['milestone_status']} | {s.get('operational_status', '')} | "
            f"{s['main_failure_reason']} | {s['last_submitted_at'] or '—'} |"
        )
    return "\n".join(lines) + "\n"
