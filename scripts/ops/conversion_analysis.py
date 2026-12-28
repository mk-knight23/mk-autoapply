#!/usr/bin/env python3
"""Read-only application conversion analysis over historical ledgers.

Builds the full funnel from ``applications.csv`` files (MK-0001 live ledger plus
any candidate ledgers), deduplicates by job identity instead of trusting every
row as an application, and ranks the causes of lost opportunities with a
recoverability verdict and the owning engineering area.

Usage:
    .venv/bin/python scripts/ops/conversion_analysis.py --ledger <csv> [--ledger <csv> ...]
    .venv/bin/python scripts/ops/conversion_analysis.py            # auto-discovers ledgers
    .venv/bin/python scripts/ops/conversion_analysis.py --json     # machine readable
    .venv/bin/python scripts/ops/conversion_analysis.py --top 50 --days 30

Nothing is written to the ledger or runtime; the markdown report goes to stdout
(or ``--out``).  All numbers are reproducible from the CSVs alone.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.common import failure_taxonomy as tax  # noqa: E402

SUBMITTED_ADJACENT = {"submitted", "submission_unknown", "needs_review"}
ATTEMPTED_STATUSES = {"submitted", "failed", "submission_unknown", "needs_review", "blocked"}

#: Employer ATS provider signatures found in job URLs.
ATS_HOST_PATTERNS: tuple[tuple[str, str], ...] = (
    ("greenhouse", r"greenhouse\.io|grnh\.se|boards\.greenhouse"),
    ("lever", r"lever\.co|jobs\.lever"),
    ("ashby", r"ashbyhq\.com|jobs\.ashby"),
    ("workable", r"workable\.com|apply\.workable"),
    ("smartrecruiters", r"smartrecruiters\.com"),
    ("teamtailor", r"teamtailor\.com"),
    ("workday", r"myworkdayjobs\.com|workday\.com"),
    ("icims", r"icims\.com"),
    ("jobvite", r"jobvite\.com"),
    ("bamboohr", r"bamboohr\.com"),
    ("recruitee", r"recruitee\.com"),
    ("personio", r"personio\.(de|com)"),
    ("breezy", r"breezy\.hr"),
    ("jazzhr", r"jazzhr\.com|applytojob\.com"),
    ("rippling", r"rippling\.com|rippling-ats"),
    ("successfactors", r"successfactors|sapsf"),
    ("taleo", r"taleo\.net"),
    ("avature", r"avature\.net"),
    ("dayforce", r"dayforcehcm|dayforce\.com"),
    ("paylocity", r"paylocity"),
    ("paycom", r"paycomonline"),
    ("ultipro", r"ultipro\.com"),
    ("adp", r"workforcenow\.adp|adp\.com"),
    ("pinpoint", r"pinpointhq\.com"),
    ("oracle", r"oraclecloud\.com|oracle\.com/hcmui"),
    ("dover", r"dover\.com"),
    ("gem", r"jobs\.gem\.com"),
    ("ripplematch", r"ripplematch"),
)
_ATS_COMPILED = [(name, re.compile(pat, re.I)) for name, pat in ATS_HOST_PATTERNS]

_AGGREGATOR_HOSTS = (
    "ziprecruiter",
    "indeed",
    "wellfound",
    "simplyhired",
    "glassdoor",
    "linkedin",
    "naukrigulf",
    "hiring.cafe",
    "hiringcafe",
    "dice.com",
    "builtin",
    "google.com",
)


def detect_ats(url: str) -> str:
    """Return the ATS provider implied by a job URL, or ``unknown``/``aggregator``."""
    u = (url or "").strip().lower()
    if not u:
        return "unknown"
    for name, rx in _ATS_COMPILED:
        if rx.search(u):
            return name
    if any(host in u for host in _AGGREGATOR_HOSTS):
        return "aggregator_page"
    return "employer_site"


def job_key(row: dict[str, str]) -> str:
    """Stable identity for a job posting: platform + job id, else normalized URL."""
    platform = (row.get("platform") or "").strip().lower()
    jid = (row.get("job_id") or "").strip()
    if jid:
        return f"{platform}:{jid}"
    url = (row.get("url") or "").strip().lower()
    url = re.sub(r"[?#].*$", "", url).rstrip("/")
    if url:
        return f"{platform}:url:{url}"
    return f"{platform}:title:{(row.get('title') or '').strip().lower()}|{(row.get('company') or '').strip().lower()}"


def _parse_ts(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def discover_ledgers(roots: Iterable[Path] | None = None) -> list[tuple[str, Path]]:
    """Find candidate ledgers: live root first, then canonical/legacy candidate roots."""
    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()

    def add(name: str, path: Path) -> None:
        resolved = path.resolve()
        if resolved in seen or not path.is_file():
            return
        seen.add(resolved)
        found.append((name, path))

    if roots:
        for root in roots:
            root = Path(root).expanduser()
            add(root.name, root / "applications.csv")
        return found

    home = Path.home()
    add("MK-0001", home / ".mk-autoapply-live" / "applications.csv")
    for data_root in (home / "mk-autoapply-data", home / ".mk-autoapply-data"):
        candidates = data_root / "candidates"
        if not candidates.is_dir():
            continue
        for child in sorted(candidates.iterdir()):
            if child.is_dir():
                add(child.name, child / "applications.csv")
    return found


def load_rows(path: Path, since: datetime | None = None) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    try:
        with path.open(newline="", encoding="utf-8", errors="replace") as fh:
            for row in csv.DictReader(fh):
                if not row.get("status"):
                    continue
                if since is not None:
                    ts = _parse_ts(row.get("timestamp", ""))
                    if ts is not None and ts.tzinfo is None:
                        ts = ts.replace(tzinfo=since.tzinfo)
                    if ts is not None and ts < since:
                        continue
                rows.append(row)
    except OSError:
        return []
    return rows


# --------------------------------------------------------------------------- analysis


def analyze(
    ledgers: list[tuple[str, Path]],
    *,
    top: int = 50,
    days: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now()
    since = now - timedelta(days=days) if days else None

    total_rows = 0
    jobs: dict[str, dict[str, Any]] = {}
    causes: dict[str, dict[str, Any]] = {}
    by_platform: dict[str, Counter] = defaultdict(Counter)
    by_candidate: dict[str, Counter] = defaultdict(Counter)
    by_ats: dict[str, Counter] = defaultdict(Counter)
    by_company: Counter = Counter()
    submitted_companies: set[str] = set()
    by_month: dict[str, Counter] = defaultdict(Counter)
    raw_reasons: Counter = Counter()
    candidate_companies: dict[str, set[str]] = defaultdict(set)

    for candidate, path in ledgers:
        for row in load_rows(path, since=since):
            total_rows += 1
            status = (row.get("status") or "").strip().lower()
            reason = row.get("reason") or ""
            platform = (row.get("platform") or "").strip().lower() or "unknown"
            company = _norm_company(row.get("company"))
            ats = detect_ats(row.get("url", ""))
            key = job_key(row)
            cause = tax.classify_outcome(status, reason)

            # --- per-job dedupe: strongest outcome wins -----------------------
            entry = jobs.setdefault(
                key,
                {
                    "candidate": candidate,
                    "platform": platform,
                    "ats": ats,
                    "company": company,
                    "rows": 0,
                    "statuses": set(),
                    "causes": set(),
                    "submitted": False,
                    "ambiguous": False,
                    "attempted": False,
                    "last_status": status,
                    "last_cause": cause.code,
                },
            )
            entry["rows"] += 1
            entry["statuses"].add(status)
            entry["causes"].add(cause.code)
            entry["last_status"] = status
            entry["last_cause"] = cause.code
            if status == "submitted":
                entry["submitted"] = True
            if status in {"submission_unknown", "needs_review"} or "after_submit" in reason:
                entry["ambiguous"] = True
            if status in ATTEMPTED_STATUSES:
                entry["attempted"] = True

            # --- counters -----------------------------------------------------
            by_platform[platform][status] += 1
            by_candidate[candidate][status] += 1
            by_ats[ats][status] += 1
            if company:
                by_company[company] += 1
                candidate_companies[candidate].add(company)
                if status == "submitted":
                    submitted_companies.add(company)
            ts = _parse_ts(row.get("timestamp", ""))
            if ts:
                by_month[ts.strftime("%Y-%m")][status] += 1

            if status not in {"submitted", "dry_run", "dry_run_skipped"}:
                raw_reasons[f"{status}::{(reason or '(empty)')[:120]}"] += 1
                bucket = causes.setdefault(
                    cause.code,
                    {
                        "code": cause.code,
                        "bucket": cause.bucket,
                        "recoverability": cause.recoverability,
                        "outcome": cause.outcome,
                        "area": cause.area,
                        "description": cause.description,
                        "fix": cause.fix,
                        "rows": 0,
                        "jobs": set(),
                        "platforms": Counter(),
                        "candidates": Counter(),
                        "reasons": Counter(),
                    },
                )
                bucket["rows"] += 1
                bucket["jobs"].add(key)
                bucket["platforms"][platform] += 1
                bucket["candidates"][candidate] += 1
                bucket["reasons"][tax.normalize_reason_code(reason)] += 1

    # --- job-level funnel ------------------------------------------------------
    unique_jobs = len(jobs)
    submitted_jobs = sum(1 for j in jobs.values() if j["submitted"])
    ambiguous_jobs = sum(1 for j in jobs.values() if j["ambiguous"] and not j["submitted"])
    attempted_jobs = sum(1 for j in jobs.values() if j["attempted"])
    ineligible_jobs = sum(
        1
        for j in jobs.values()
        if not j["attempted"]
        and not j["submitted"]
        and j["last_cause"] in {"ineligible_restriction", "outside_target_roles", "role_seniority_mismatch", "expired_posting"}
    )
    duplicate_jobs = sum(
        1 for j in jobs.values() if not j["attempted"] and j["last_cause"] in {"company_already_applied", "requisition_already_applied"}
    )
    recoverable_jobs = sum(
        1
        for j in jobs.values()
        if not j["submitted"]
        and not j["ambiguous"]
        and j["last_cause"] in {c for c, d in causes.items() if tax.is_recoverable(_cause_from(d))}
    )

    cause_list = []
    for c in causes.values():
        rec_status = "open"
        cause_list.append(
            {
                "code": c["code"],
                "bucket": c["bucket"],
                "recoverability": c["recoverability"],
                "outcome": c["outcome"],
                "area": c["area"],
                "description": c["description"],
                "fix": c["fix"],
                "rows": c["rows"],
                "jobs": len(c["jobs"]),
                "platforms": dict(c["platforms"].most_common(6)),
                "candidates": dict(c["candidates"].most_common()),
                "top_reasons": dict(c["reasons"].most_common(5)),
                "implementation_status": rec_status,
            }
        )
    cause_list.sort(key=lambda d: (-d["jobs"], -d["rows"]))
    for i, item in enumerate(cause_list[:top], 1):
        item["rank"] = i

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "window_days": days,
        "ledgers": [{"candidate": c, "path": str(p)} for c, p in ledgers],
        "rows_total": total_rows,
        "funnel": {
            "jobs_discovered": unique_jobs,
            "jobs_attempted": attempted_jobs,
            "jobs_submitted": submitted_jobs,
            "jobs_unknown_submission": ambiguous_jobs,
            "jobs_ineligible": ineligible_jobs,
            "jobs_duplicate": duplicate_jobs,
            "jobs_recoverable": recoverable_jobs,
        },
        "dedupe": {
            "rows_total": total_rows,
            "unique_jobs": unique_jobs,
            "rows_per_job": round(total_rows / unique_jobs, 2) if unique_jobs else 0.0,
        },
        "status_totals": dict(Counter(s for j in jobs.values() for s in j["statuses"])),
        "by_platform": {k: dict(v) for k, v in sorted(by_platform.items())},
        "by_candidate": {k: dict(v) for k, v in sorted(by_candidate.items())},
        "by_ats": {k: dict(v) for k, v in sorted(by_ats.items(), key=lambda kv: -sum(kv[1].values()))},
        "by_month": {k: dict(v) for k, v in sorted(by_month.items())},
        "companies": {
            "unique": len(by_company),
            "submitted": len(submitted_companies),
            "per_candidate": {c: len(v) for c, v in candidate_companies.items()},
        },
        "causes": cause_list,
        "top_raw_reasons": dict(raw_reasons.most_common(30)),
    }


def _cause_from(d: dict[str, Any]) -> tax.Cause:
    return tax.Cause(
        code=d["code"],
        bucket=d["bucket"],
        recoverability=d["recoverability"],
        outcome=d["outcome"],
        area=d["area"],
        description=d["description"],
        fix=d.get("fix", ""),
    )


def _norm_company(name: str | None) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


# --------------------------------------------------------------------------- rendering


def render_markdown(report: dict[str, Any], *, top: int = 50) -> str:
    lines: list[str] = []
    f = report["funnel"]
    lines.append("# MK AutoApply — Application Conversion Analysis")
    lines.append("")
    lines.append(f"Generated: {report['generated_at']}  •  window: {report['window_days'] or 'all time'}")
    lines.append("")
    lines.append("## Ledger inputs")
    for L in report["ledgers"]:
        lines.append(f"- `{L['candidate']}` → `{L['path']}`")
    lines.append("")
    lines.append("## Deduplication")
    lines.append(f"- Ledger rows: **{report['rows_total']:,}**")
    lines.append(f"- Unique jobs: **{f['jobs_discovered']:,}** (avg {report['dedupe']['rows_per_job']} rows/job)")
    lines.append("")
    lines.append("## Funnel")
    lines.append("| Stage | Jobs |")
    lines.append("|---|---:|")
    for key in (
        "jobs_discovered",
        "jobs_attempted",
        "jobs_submitted",
        "jobs_unknown_submission",
        "jobs_recoverable",
        "jobs_duplicate",
        "jobs_ineligible",
    ):
        lines.append(f"| {key.replace('jobs_', '').replace('_', ' ')} | {f[key]:,} |")
    lines.append("")
    lines.append("## By platform")
    lines.append("| Platform | Submitted | Failed | Skipped | Unknown |")
    lines.append("|---|---:|---:|---:|---:|")
    for platform, counts in sorted(report["by_platform"].items(), key=lambda kv: -sum(kv[1].values())):
        lines.append(
            f"| {platform} | {counts.get('submitted', 0):,} | {counts.get('failed', 0):,} | "
            f"{counts.get('skipped', 0):,} | {counts.get('submission_unknown', 0) + counts.get('needs_review', 0):,} |"
        )
    lines.append("")
    lines.append("## By ATS provider (from job URL)")
    lines.append("| ATS | Rows | Submitted | Skipped | Failed |")
    lines.append("|---|---:|---:|---:|---:|")
    for ats, counts in report["by_ats"].items():
        lines.append(
            f"| {ats} | {sum(counts.values()):,} | {counts.get('submitted', 0):,} | "
            f"{counts.get('skipped', 0):,} | {counts.get('failed', 0):,} |"
        )
    lines.append("")
    lines.append("## Top causes of lost opportunities")
    lines.append("")
    lines.append("| # | Cause | Bucket | Recoverability | Jobs | Rows | Area |")
    lines.append("|---:|---|---|---|---:|---:|---|")
    for c in report["causes"][:top]:
        lines.append(
            f"| {c.get('rank', '')} | {c['code']} | {c['bucket']} | {c['recoverability']} | "
            f"{c['jobs']:,} | {c['rows']:,} | {c['area']} |"
        )
    lines.append("")
    lines.append("## Prioritized recovery backlog")
    backlog = [c for c in report["causes"] if c["recoverability"] in {tax.REC_HIGH, tax.REC_MEDIUM}][:top]
    backlog.sort(key=lambda c: (-c["jobs"], 0 if c["recoverability"] == tax.REC_HIGH else 1))
    lines.append("| Priority | Cause | Jobs recoverable | Recoverability | Fix |")
    lines.append("|---:|---|---:|---|---|")
    for i, c in enumerate(backlog, 1):
        lines.append(f"| {i} | {c['code']} | {c['jobs']:,} | {c['recoverability']} | {c['fix']} |")
    lines.append("")
    lines.append("## Companies")
    lines.append(
        f"- Unique companies in ledger: **{report['companies']['unique']:,}**  •  "
        f"companies with ≥1 confirmed submission: **{report['companies']['submitted']:,}**"
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ledger", action="append", default=[], help="path to an applications.csv (repeatable)")
    parser.add_argument("--root", action="append", default=[], help="runtime root containing applications.csv")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    parser.add_argument("--top", type=int, default=50)
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--out", default=None, help="write report to this file instead of stdout")
    args = parser.parse_args(argv)

    ledgers: list[tuple[str, Path]] = []
    for i, raw in enumerate(args.ledger):
        p = Path(raw).expanduser()
        ledgers.append((p.parent.parent.name if "candidates" in p.parts else f"ledger-{i + 1}", p))
    if args.root:
        ledgers.extend(discover_ledgers([Path(r) for r in args.root]))
    if not ledgers:
        ledgers = discover_ledgers()

    report = analyze(ledgers, top=args.top, days=args.days)
    text = json.dumps(report, indent=2, default=str) if args.json else render_markdown(report, top=args.top)
    if args.out:
        Path(args.out).expanduser().write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
