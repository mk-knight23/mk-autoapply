"""Print/write the 500-per-platform milestone report from the real ledger.

    .venv/bin/python scripts/ops/milestone.py            # write logs/milestone.{json,md} + print table
    .venv/bin/python scripts/ops/milestone.py --json     # machine-readable only
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.milestones import (  # noqa: E402
    DISCOVERY_ONLY,
    MILESTONE_PLATFORMS,
    load_ledger,
    render_markdown,
    summarize,
)
from scripts.ops.routine import parse_running_platforms  # noqa: E402

_ATS_TO_MILESTONE = {"greenhouse": ["greenhouse", "mygreenhouse"], "lever": ["lever"], "ashby": ["ashby"]}


def _running_platforms() -> set[str]:
    try:
        out = subprocess.run(["ps", "aux"], capture_output=True, text=True, timeout=20, check=False).stdout
    except Exception:
        return set()
    raw = parse_running_platforms(out)
    running = set(raw)
    if "ats" in raw:
        running.update({"greenhouse", "lever", "ashby"})
    if "mygreenhouse" in raw:
        running.add("greenhouse")
    return running


def _recent_health(hours: int = 24) -> dict[str, list[tuple[str, str, str]]]:
    """platform -> list of (timestamp, event, detail) from logs/account_health.csv."""
    path = ROOT / "logs" / "account_health.csv"
    cutoff = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    out: dict[str, list[tuple[str, str, str]]] = {}
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.reader(fh):
            if len(row) < 3 or row[0] < cutoff:
                continue
            out.setdefault(row[1].strip().lower(), []).append((row[0], row[2].strip(), row[3] if len(row) > 3 else ""))
    return out


def _blocked_reason(events: list[tuple[str, str, str]]) -> str:
    for ts, event, detail in reversed(events):
        low = (event + " " + detail).lower()
        if "security_check" in low or "datadome" in low:
            return f"bot security check ({event} at {ts[:16]})"
        if "active_cap_reached" in low:
            return f"account active-application cap ({detail[:80]})"
        if "needs_login" in low or "auth" in low or "session" in low:
            return f"session/auth: {event} {detail[:60]}"
    return ""


def enrich_operational(report: dict) -> dict:
    running = _running_platforms()
    health = _recent_health()
    for plat in MILESTONE_PLATFORMS:
        s = report["platforms"][plat]
        events: list[tuple[str, str, str]] = []
        for ledger_plat in [plat] + _ATS_TO_MILESTONE.get(plat, []):
            events.extend(health.get(ledger_plat, []))
        events.sort()
        blocked = _blocked_reason(events)
        if plat in DISCOVERY_ONLY:
            status = "Discovery Only"
        elif plat in running:
            status = "Working"
        elif blocked:
            status = "Externally Blocked"
        elif s["confirmed_today"] > 0 or s["last_execution_at"]:
            status = "Partially Working"
        else:
            status = "Broken" if s["failed"] else "Not Started"
        s["operational_status"] = status
        s["current_blocker"] = blocked
        if blocked and s["milestone_status"] != "Target Achieved":
            s["milestone_status"] = "Target Blocked"
        if status == "Working":
            s["next_scheduled_action"] = "running now (supervisor active)"
        elif blocked:
            s["next_scheduled_action"] = "next routine tick; blocked externally until resolved"
        elif plat in DISCOVERY_ONLY:
            s["next_scheduled_action"] = "discovery only; no submission API (manual handoff)"
        else:
            s["next_scheduled_action"] = "next routine tick"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Write the 500-per-platform milestone report.")
    parser.add_argument("--json", action="store_true", help="print JSON only")
    parser.add_argument("--out", default="logs/milestone.json")
    args = parser.parse_args()

    rows = load_ledger(ROOT / "applications.csv")
    report = enrich_operational(summarize(rows))
    out_json = ROOT / args.out
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md = render_markdown(report)
    (ROOT / "logs" / "milestone.md").write_text(md, encoding="utf-8")
    docs_md = ROOT / "docs" / "MILESTONE_REPORT.md"
    if docs_md.parent.exists():
        docs_md.write_text(md, encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
