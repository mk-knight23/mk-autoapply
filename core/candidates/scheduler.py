"""Independent persistent multi-candidate scheduler (time zones, caps, fair sequential execution)."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.candidates.context import CandidateContext
from core.candidates.storage import CandidateRegistry


def _count_window_submissions(csv_path: Path, now_local: datetime) -> tuple[int, int]:
    """Return (submitted_today, submitted_last_7d) from candidate's own applications.csv."""
    if not csv_path.is_file():
        return 0, 0
    day_prefix = now_local.strftime("%Y-%m-%d")
    week_cutoff = (now_local - timedelta(days=7)).strftime("%Y-%m-%d")
    today_cnt = 0
    week_cnt = 0
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if (row.get("status") or "").strip().lower() != "submitted":
                continue
            ts = (row.get("timestamp") or "").strip()[:10]
            if ts == day_prefix:
                today_cnt += 1
            if ts >= week_cutoff:
                week_cnt += 1
    return today_cnt, week_cnt


def evaluate_schedule_eligibility(
    candidate: dict[str, Any],
    schedule: dict[str, Any],
    ctx: CandidateContext,
    *,
    repo_root: Path | str = ".",
    now_utc: datetime | None = None,
) -> tuple[bool, str]:
    """Return (eligible, reason) checking STOP, pause, auth, timezone window, and caps."""
    if (Path(repo_root) / "PAUSE").exists():
        return False, "global_pause_active"
    if ctx.is_stopped(repo_root):
        return False, "stop_file_active"
    if str(candidate.get("status") or "").lower() != "active":
        return False, f"candidate_status_{candidate.get('status')}"
    if not schedule.get("enabled"):
        return False, "schedule_disabled"

    auth_ok, auth_reason = ctx.authorization_is_valid()
    if not auth_ok:
        return False, auth_reason

    mode = str(schedule.get("mode") or "dry_run").strip().lower()
    if mode == "live":
        can_live, live_reason = ctx.can_submit(send=True)
        if not can_live:
            return False, live_reason

    tz_name = str(schedule.get("timezone") or "UTC").strip()
    tz: tzinfo
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = timezone.utc

    utc_now = now_utc or datetime.now(timezone.utc)
    if utc_now.tzinfo is None:
        utc_now = utc_now.replace(tzinfo=timezone.utc)
    local_now = utc_now.astimezone(tz)

    working_days = [str(d).strip().lower()[:3] for d in (schedule.get("working_days") or []) if str(d).strip()]
    day_abbr = local_now.strftime("%a").lower()[:3]
    if working_days and day_abbr not in working_days:
        return False, f"outside_working_day_{day_abbr}"

    start_h = int(schedule.get("start_hour", 0))
    end_h = int(schedule.get("end_hour", 23))
    hour = local_now.hour
    if start_h <= end_h:
        if not (start_h <= hour <= end_h):
            return False, f"outside_window_{hour}h"
    else:
        if hour < start_h and hour > end_h:
            return False, f"outside_window_{hour}h"

    daily_limit = int(schedule.get("daily_limit") or candidate.get("daily_limit") or 25)
    weekly_limit = int(schedule.get("weekly_limit") or (daily_limit * 5))
    today_cnt, week_cnt = _count_window_submissions(ctx.csv_path, local_now)
    if today_cnt >= daily_limit:
        return False, f"daily_limit_reached_{today_cnt}/{daily_limit}"
    if week_cnt >= weekly_limit:
        return False, f"weekly_limit_reached_{week_cnt}/{weekly_limit}"

    return True, "eligible"


def run_scheduler_tick(
    registry: CandidateRegistry,
    *,
    now_utc: datetime | None = None,
    limit_per_candidate: int = 5,
    executor: Callable[[CandidateContext, dict[str, Any]], int] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate all enabled candidate schedules cleanly in fair LRU order and invoke runner."""
    schedules = registry.list_schedules(enabled_only=True)
    # Fair ordering: least-recently-run candidate runs first.
    schedules.sort(key=lambda s: str(s.get("last_run_at") or ""))
    results: list[dict[str, Any]] = []

    for sched in schedules:
        cid = str(sched["candidate_id"])
        try:
            cand = registry.get_candidate(cid)
            ctx = registry.get_context(cid)
        except KeyError:
            continue

        ok, reason = evaluate_schedule_eligibility(
            cand, sched, ctx, repo_root=registry.repo_root, now_utc=now_utc
        )
        if not ok:
            results.append({"candidate_id": cid, "executed": False, "reason": reason})
            continue

        # Re-check authorization right before invocation.
        auth_ok, auth_reason = ctx.authorization_is_valid()
        if not auth_ok:
            results.append({"candidate_id": cid, "executed": False, "reason": auth_reason})
            continue

        mode = str(sched.get("mode") or "dry_run").strip().lower()
        platforms = sched.get("allowed_platforms") or ["ats"]
        platform_arg = ",".join(str(p).strip().lower() for p in platforms if str(p).strip()) or "ats"

        if executor is not None:
            rc = executor(ctx, sched)
        else:
            cmd = [
                sys.executable,
                "-u",
                str(registry.repo_root / "scripts" / "run.py"),
                "--candidate",
                cid,
                "--data-dir",
                str(registry.data_dir),
                "--platform",
                platform_arg,
                "--limit",
                str(max(1, int(limit_per_candidate))),
            ]
            if mode == "live" and ctx.can_submit(send=True)[0]:
                cmd.append("--send")
            proc = subprocess.run(cmd, cwd=str(registry.repo_root), check=False, timeout=600)
            rc = int(proc.returncode)

        registry.mark_schedule_ran(cid, result_json=json.dumps({"returncode": rc, "mode": mode}))
        results.append({"candidate_id": cid, "executed": True, "returncode": rc, "mode": mode})

    return results
