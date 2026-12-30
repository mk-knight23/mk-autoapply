"""Independent persistent multi-candidate scheduler (time zones, caps, fair sequential execution)."""

from __future__ import annotations

import csv
try:
    import fcntl
except ImportError:  # Platforms without advisory locks must not run unlocked.
    fcntl = None  # type: ignore[assignment]
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.candidates.context import CandidateContext
from core.candidates.storage import CandidateRegistry


from core.candidates.allowlist import load_allowlist


def _count_window_submissions(csv_path: Path, now_local: datetime) -> tuple[int, int]:
    """Return (submitted_today, submitted_last_7d) from candidate's own applications.csv."""
    if not csv_path.is_file():
        return 0, 0
    day_prefix = now_local.strftime("%Y-%m-%d")
    week_cutoff = (now_local - timedelta(days=6)).strftime("%Y-%m-%d")
    today_cnt = 0
    week_cnt = 0
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if not reader.fieldnames or not {"timestamp", "status"}.issubset(reader.fieldnames):
            raise ValueError("invalid application ledger")
        for row in reader:
            if (row.get("status") or "").strip().lower() != "submitted":
                continue
            raw = (row.get("timestamp") or "").strip()
            try:
                stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if stamp.tzinfo is not None:
                    stamp = stamp.astimezone(now_local.tzinfo)
                ts = stamp.date().isoformat()
            except (ValueError, OverflowError):
                # Legacy dry-run display accepts date prefixes. Live dispatch separately
                # requires a valid offset on every recorded submission.
                ts = raw[:10]
            if ts == day_prefix:
                today_cnt += 1
            if week_cutoff <= ts <= day_prefix:
                week_cnt += 1
    return today_cnt, week_cnt


def _count_verified_window_submissions(csv_path: Path, now_local: datetime) -> tuple[int, int]:
    """Count only when every submitted timestamp carries an explicit UTC offset."""
    if not csv_path.is_file():
        return 0, 0
    today = now_local.date()
    cutoff = today - timedelta(days=6)
    daily = weekly = 0
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"timestamp", "status"}.issubset(reader.fieldnames):
            raise ValueError("invalid application ledger")
        for row in reader:
            if (row.get("status") or "").strip().lower() != "submitted":
                continue
            try:
                timestamp = datetime.fromisoformat((row.get("timestamp") or "").replace("Z", "+00:00"))
                if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                    raise ValueError("naive timestamp")
                local_date = timestamp.astimezone(now_local.tzinfo).date()
            except (ValueError, OverflowError):
                raise ValueError("unverifiable submission timestamp") from None
            daily += local_date == today
            weekly += cutoff <= local_date <= today
    return daily, weekly


def effective_limits(schedule: dict[str, Any] | None, candidate: dict[str, Any] | None) -> tuple[int, int]:
    """Return ``(daily_limit, weekly_limit)`` for a candidate; **0 means unlimited**.

    A schedule/candidate row that stores 0 (or the literal string ``unlimited``) opts out of
    the quota entirely — the operator's explicit "no daily/weekly limit" setting. Missing
    values keep the historical defaults (25/day, 5x weekly).
    """
    def _num(raw: Any, default: int | None) -> int:
        if raw is None:
            return -1 if default is None else int(default)
        if isinstance(raw, str) and raw.strip().lower() in {"unlimited", "none", "inf", "no_limit"}:
            return 0
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return -1 if default is None else int(default)

    sched = schedule or {}
    cand = candidate or {}
    daily = _num(sched.get("daily_limit"), None)
    if daily < 0:
        daily = _num(cand.get("daily_limit"), 25)
    weekly = _num(sched.get("weekly_limit"), None)
    if weekly < 0:
        weekly = _num(cand.get("weekly_limit"), daily * 5 if daily > 0 else 0)
    return daily, weekly


def evaluate_schedule_eligibility(
    candidate: dict[str, Any],
    schedule: dict[str, Any],
    ctx: CandidateContext,
    *,
    repo_root: Path | str = ".",
    now_utc: datetime | None = None,
    allowlist: set[str] | None = None,
) -> tuple[bool, str]:
    """Return (eligible, reason) checking STOP, pause, allowlist, auth, timezone window, and caps."""
    if allowlist is not None and str(candidate.get("candidate_id") or "") not in allowlist:
        return False, "not_in_campaign_allowlist"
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
    except (ZoneInfoNotFoundError, ValueError):
        if mode == "live":
            return False, "invalid_timezone"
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

    daily_limit, weekly_limit = effective_limits(schedule, candidate)
    try:
        today_cnt, week_cnt = _count_window_submissions(ctx.csv_path, local_now)
    except (OSError, UnicodeError, csv.Error, ValueError):
        return False, "application_ledger_unreadable"
    # 0 = unlimited (owner setting: no daily/weekly cap).
    if daily_limit > 0 and today_cnt >= daily_limit:
        return False, f"daily_limit_reached_{today_cnt}/{daily_limit}"
    if weekly_limit > 0 and week_cnt >= weekly_limit:
        return False, f"weekly_limit_reached_{week_cnt}/{weekly_limit}"

    return True, "eligible"


def _run_scheduler_tick_unlocked(
    registry: CandidateRegistry,
    *,
    now_utc: datetime | None = None,
    limit_per_candidate: int = 5,
    executor: Callable[[CandidateContext, dict[str, Any]], int] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate all enabled candidate schedules cleanly in fair LRU order and invoke runner."""
    schedules = registry.list_schedules(enabled_only=True)
    # Explicit campaign allowlist (MK-0001 exclusion persists across restarts via the data root).
    allowlist = load_allowlist(registry.data_dir)
    # Fair ordering: least-recently-run candidate runs first.
    schedules.sort(key=lambda s: str(s.get("last_run_at") or ""))
    results: list[dict[str, Any]] = []

    for sched in schedules:
        cid = str(sched["candidate_id"])
        try:
            cand = registry.get_candidate(cid)
            ctx = registry.get_context(cid)
        except KeyError:
            results.append({"candidate_id": cid, "executed": False, "reason": "unknown_candidate"})
            continue

        ok, reason = evaluate_schedule_eligibility(
            cand, sched, ctx, repo_root=registry.repo_root, now_utc=now_utc, allowlist=allowlist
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
        platforms = list(dict.fromkeys(str(p).strip().lower() for p in platforms if str(p).strip())) or ["ats"]
        run_limit = max(1, int(limit_per_candidate))
        if mode == "live":
            if "all" in platforms:
                results.append({"candidate_id": cid, "executed": False, "reason": "aggregate_platform_not_supported_for_live_schedule"})
                continue
            try:
                tz = ZoneInfo(str(sched.get("timezone") or "UTC"))
            except (ZoneInfoNotFoundError, ValueError):
                results.append({"candidate_id": cid, "executed": False, "reason": "invalid_timezone"})
                continue
            current = now_utc or datetime.now(timezone.utc)
            if current.tzinfo is None:
                current = current.replace(tzinfo=timezone.utc)
            try:
                today, week = _count_verified_window_submissions(ctx.csv_path, current.astimezone(tz))
            except (ValueError, OSError, UnicodeError, csv.Error):
                results.append({"candidate_id": cid, "executed": False, "reason": "submission_timestamp_unverifiable"})
                continue
            daily, weekly = effective_limits(sched, cand)
            # 0 = unlimited: no quota bound on this tick.
            bounds = []
            if daily > 0:
                bounds.append(daily - today)
            if weekly > 0:
                bounds.append(weekly - week)
            remaining = min(bounds) if bounds else None
            if remaining is not None and remaining <= 0:
                results.append({"candidate_id": cid, "executed": False, "reason": "application_limit_reached"})
                continue
            if remaining is not None:
                # Runner applies --limit independently per platform, so bound their sum.
                platforms = platforms[:remaining]
                run_limit = min(run_limit, remaining // len(platforms))
        platform_arg = ",".join(platforms)

        if mode == "live":
            can_live, live_reason = ctx.can_submit(send=True)
            if not can_live:
                results.append({"candidate_id": cid, "executed": False, "reason": live_reason})
                continue

        if ctx.is_stopped(registry.repo_root):
            results.append({"candidate_id": cid, "executed": False, "reason": "stop_file_active"})
            continue
        if executor is not None:
            try:
                rc = executor(ctx, sched)
            except Exception as exc:  # crash recovery: one candidate failure must not abort the tick
                registry.mark_schedule_ran(
                    cid, result_json=json.dumps({"reason": "runner_error", "error": type(exc).__name__, "mode": mode})
                )
                results.append({"candidate_id": cid, "executed": False,
                                "reason": f"runner_error:{type(exc).__name__}", "mode": mode})
                continue
        else:
            campaign_cfg = ctx.workspace_dir / "campaign.yaml"
            cfg_args: list[str] = []
            if campaign_cfg.exists():
                # Candidate workspaces keep their own campaign config; the repo root
                # typically has no config.yaml, so without this the runner fails with
                # FileNotFoundError before applying anything.
                cfg_args = ["--config", str(campaign_cfg)]
            cmd = [
                sys.executable,
                "-u",
                str(registry.repo_root / "scripts" / "run.py"),
                "--candidate",
                cid,
                "--data-dir",
                str(registry.data_dir),
                *cfg_args,
                "--platform",
                platform_arg,
                "--limit",
                str(run_limit),
            ]
            if mode == "live":
                cmd.append("--send")
            if ctx.is_stopped(registry.repo_root):
                results.append({"candidate_id": cid, "executed": False, "reason": "stop_file_active"})
                continue
            try:
                proc = subprocess.run(cmd, cwd=str(registry.repo_root), check=False, timeout=600)
            except subprocess.TimeoutExpired:
                # Outcome may be ambiguous: require manual review before retry.
                registry.pause_candidate(cid)
                registry.mark_schedule_ran(cid, result_json=json.dumps({"reason": "runner_timeout", "mode": mode}))
                results.append({"candidate_id": cid, "executed": True, "reason": "runner_timeout", "mode": mode})
                continue
            except OSError as exc:
                registry.mark_schedule_ran(cid, result_json=json.dumps({"reason": "runner_spawn_error", "error": type(exc).__name__}))
                results.append({"candidate_id": cid, "executed": False, "reason": f"runner_spawn_error:{type(exc).__name__}", "mode": mode})
                continue
            rc = int(proc.returncode)

        registry.mark_schedule_ran(cid, result_json=json.dumps({"returncode": rc, "mode": mode}))
        results.append({"candidate_id": cid, "executed": True, "returncode": rc, "mode": mode})

    return results


def run_scheduler_tick(
    registry: CandidateRegistry,
    *,
    now_utc: datetime | None = None,
    limit_per_candidate: int = 5,
    executor: Callable[[CandidateContext, dict[str, Any]], int] | None = None,
) -> list[dict[str, Any]]:
    """Run one tick under an exclusive, non-blocking registry-wide process lock."""
    if fcntl is None:
        return [{"executed": False, "reason": "scheduler_lock_unavailable"}]
    lock_path = registry.data_dir / ".scheduler.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return [{"executed": False, "reason": "scheduler_locked"}]
        try:
            return _run_scheduler_tick_unlocked(
                registry, now_utc=now_utc, limit_per_candidate=limit_per_candidate, executor=executor
            )
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
