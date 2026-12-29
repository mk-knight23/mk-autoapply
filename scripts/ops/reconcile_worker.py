#!/usr/bin/env python3
"""Read-only campaign reconciliation report writer (STATUS.md).

Counts confirmed applications only where evidence exists (screenshot in the
evidence index, explicit application id/receipt, or an explicitly supplied
employer-email evidence map). Everything else submitted/uncertain is listed
under "Unverified — do not retry". Writes only the report file (atomic 0600).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from core.orchestration.ats_family import family_from_url


def _provider(row: dict[str, str]) -> str:
    platform = (row.get("platform") or "").strip().lower()
    if platform == "ats":
        fam = family_from_url(row.get("url") or "")
        return fam or "ats"
    return platform or "unknown"


def reconcile_rows(
    ledger_path: str | Path,
    *,
    since: str,
    evidence_index: str | Path | None = None,
    extra_evidence: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    proof: dict[str, str] = {}
    if evidence_index:
        idx = Path(evidence_index)
        if idx.exists():
            for line in idx.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                file_path = str(event.get("file") or "")
                if file_path and Path(file_path).is_file():
                    proof[str(event.get("url") or "")] = file_path

    confirmed: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    held: list[tuple[str, str, str, str]] = []
    assisted: list[tuple[str, str, str]] = []
    extra_evidence = extra_evidence or {}
    ledger = Path(ledger_path)
    if not ledger.exists():
        return {"confirmed": [], "held": [], "assisted": [], "by_provider": {}}
    with ledger.open("r", encoding="utf-8", newline="", errors="replace") as fh:
        for row in csv.DictReader(fh):
            if (row.get("timestamp") or "")[:10] < since:
                continue
            if not row.get("status"):
                continue
            provider = _provider(row)
            url = row.get("url") or ""
            reason = row.get("reason") or ""
            job_id = row.get("job_id") or ""
            record = (provider, row.get("company") or "", row.get("title") or "")
            evidence = ""
            if row.get("status") == "submitted":
                if url in proof:
                    evidence = f"[Screenshot]({proof[url]})"
                elif job_id in extra_evidence:
                    ev = extra_evidence[job_id]
                    evidence = ev.get("markdown") or f"[Employer email]({ev.get('url') or ''})"
                elif provider == "wellfound" and row.get("application_id"):
                    evidence = "Application ID " + str(row.get("application_id"))
                elif reason == "naukrigulf_api_receipt":
                    evidence = "Explicit API receipt"
            if evidence:
                confirmed[(provider, job_id)] = (*record, evidence)
            elif reason == "step_filled_hand_off":
                assisted.append(record)
            elif row.get("status") in ("submitted", "submission_unknown", "needs_review") or \
                    "captcha_after_submit" in reason:
                held.append((*record, reason))
    by_provider = Counter(v[0] for v in confirmed.values())
    return {
        "confirmed": list(confirmed.values()),
        "held": held,
        "assisted": assisted,
        "by_provider": dict(by_provider),
    }


def write_report(report: dict[str, Any], out_path: str | Path, since: str) -> str:
    lines = [
        "# Campaign evidence",
        datetime.now().astimezone().isoformat(timespec="seconds"),
        "",
        f"Verified since {since} · {len(report['confirmed'])}",
        "",
    ]
    for provider, count in sorted(report["by_provider"].items()):
        lines.append(f"- {provider} — {count}/100")
    sections = [
        ("Verified", report["confirmed"]),
        ("Unverified — do not retry", report["held"]),
        ("Assisted handoffs — check manually", report["assisted"]),
    ]
    for name, rows in sections:
        lines += ["", f"## {name}", ""]
        for row in rows:
            lines.append("- " + " · ".join(str(x) for x in row))
    text = "\n".join(lines) + "\n"
    dest = Path(out_path)
    tmp = dest.with_name(dest.name + f".tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    os.replace(tmp, dest)
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default="applications.csv")
    ap.add_argument("--evidence-index", default="logs/evidence/index.jsonl")
    ap.add_argument("--extra-evidence", default="", help="JSON map job_id -> {markdown|url}")
    ap.add_argument("--out", default="STATUS.md")
    ap.add_argument("--since", default=date.today().isoformat())
    ap.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args()
    extra: dict[str, dict[str, str]] = {}
    if args.extra_evidence:
        p = Path(args.extra_evidence)
        if p.exists():
            try:
                extra = json.loads(p.read_text(encoding="utf-8")) or {}
            except ValueError:
                extra = {}
    report = reconcile_rows(
        args.ledger, since=args.since,
        evidence_index=args.evidence_index or None, extra_evidence=extra,
    )
    write_report(report, args.out, args.since)
    summary = {
        "since": args.since,
        "confirmed": len(report["confirmed"]),
        "unverified": len(report["held"]),
        "assisted": len(report["assisted"]),
        "by_provider": report["by_provider"],
        "out": args.out,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
