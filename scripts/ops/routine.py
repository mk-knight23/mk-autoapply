"""Daily apply routine: top every ready platform up to its per-platform submission target.

Idempotent by design — safe to run from cron every couple of hours:

  * a platform already at (or above) today's target is left alone        -> done
  * a platform with a live supervisor/runner is left alone               -> running
  * every other platform is verified (profile-first, populated when facts
    are missing), then a detached ``supervise.py`` is launched for exactly
    the remaining gap (target - submitted_today).

The routine never kills anything, never bypasses the profile gate, and never
solves a CAPTCHA. STOP/PAUSE files still stop it.

    .venv/bin/python scripts/ops/routine.py                # top up to 100/platform, launch
    .venv/bin/python scripts/ops/routine.py --status       # report only, launch nothing
    .venv/bin/python scripts/ops/routine.py --target 150 --platforms ats,indeed
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.profile.adapters import PROFILE_PLATFORMS  # noqa: E402

PLATFORMS = ("ats", "ziprecruiter", "mygreenhouse", "indeed", "wellfound", "simplyhired", "naukrigulf", "linkedin", "dice", "builtin")
CDP_VERSION_URL = "http://127.0.0.1:9222/json/version"
READY_STATES = ("ready", "not_applicable")


# --------------------------------------------------------------------------- pure helpers


def submitted_counts(csv_path: Path | str, day: str) -> dict[str, int]:
    """Confirmed submissions per platform for ``day`` (YYYY-MM-DD) from the ledger."""
    path = Path(csv_path)
    counts: dict[str, int] = {}
    if not path.exists():
        return counts
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            ts = (row.get("timestamp") or "").strip()
            if not ts.startswith(day):
                continue
            if (row.get("status") or "").strip() != "submitted":
                continue
            platform = (row.get("platform") or "").strip().lower()
            counts[platform] = counts.get(platform, 0) + 1
    return counts


def parse_running_platforms(ps_output: str) -> set[str]:
    """Platforms that already have a live supervisor or runner process."""
    names: set[str] = set()
    for line in ps_output.splitlines():
        if "supervise.py" not in line and "scripts/run.py" not in line:
            continue
        if "grep" in line:
            continue
        match = re.search(r"--platform\s+([A-Za-z0-9_,]+)", line)
        if not match:
            continue
        value = match.group(1).lower()
        if value == "all":
            names.update(PLATFORMS)
        else:
            names.update(part.strip() for part in value.split(",") if part.strip())
    return names


def plan_actions(
    counts: dict[str, int],
    running: set[str],
    platforms: tuple[str, ...] | list[str],
    target: int,
) -> list[tuple[str, str, int]]:
    """Return (platform, action, remaining) where action is done | running | top_up."""
    plan: list[tuple[str, str, int]] = []
    for platform in platforms:
        have = counts.get(platform, 0)
        remaining = max(target - have, 0)
        if have >= target:
            plan.append((platform, "done", 0))
        elif platform in running:
            plan.append((platform, "running", remaining))
        else:
            plan.append((platform, "top_up", remaining))
    return plan


def chrome_is_up(timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(CDP_VERSION_URL, timeout=timeout) as resp:  # nosec B310
            return resp.status == 200
    except Exception:
        return False


# --------------------------------------------------------------------------- side-effecting helpers


def ps_snapshot() -> str:
    try:
        return subprocess.run(
            ["ps", "aux"], capture_output=True, text=True, timeout=20, check=False
        ).stdout
    except Exception:
        return ""


def ensure_chrome() -> None:
    if chrome_is_up():
        return
    subprocess.run(
        [sys.executable, "scripts/start_chrome.py"],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )


def run_hiringcafe_discovery(timeout: int = 180) -> str:
    """One HiringCafe discovery pass (MCP search) that appends new jobs to its queue.

    HiringCafe is discovery-only (no submission API; job pages sit behind a Cloudflare
    browser check), so this never submits. New records land in
    ``queue/portal_hiringcafe.jsonl`` for the assisted/handoff path.
    """
    script = ROOT / "scripts" / "tools" / "discover_hiringcafe.py"
    if not script.exists():
        return "discovery script missing"
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--posted-within", "3", "--limit", "50"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001 - discovery must never break the routine
        return f"error: {str(exc)[:80]}"
    tail = [ln.strip() for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    return tail[-1] if tail else f"exit={proc.returncode}"


def run_thehub_discovery(timeout: int = 180) -> str:
    """One The Hub discovery pass (Nordic/EU startup jobs) — discovery only, never submits."""
    script = ROOT / "scripts" / "tools" / "discover_thehub.py"
    if not script.exists():
        return "discovery script missing"
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--posted-within", "14", "--limit", "6"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001 - discovery must never break the routine
        return f"error: {str(exc)[:80]}"
    tail = [ln.strip() for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    return tail[-1] if tail else f"exit={proc.returncode}"


def exclude_ambiguous() -> str:
    """Mark ambiguous-outcome jobs completed so a restart never duplicates them."""
    proc = subprocess.run(
        [sys.executable, "scripts/ops/exclude_ambiguous.py"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    tail = (proc.stdout or "").strip().splitlines()
    return tail[-1] if tail else "exclude_ambiguous: no output"


def profile_checkable(platforms: list[str]) -> tuple[list[str], list[str]]:
    """Split platforms into (profile-checkable, no-profile-concept e.g. ats)."""
    checkable = [p for p in platforms if p in PROFILE_PLATFORMS]
    others = [p for p in platforms if p not in PROFILE_PLATFORMS]
    return checkable, others


def load_recorded_status(path: Path | str) -> dict[str, dict]:
    """Last recorded per-platform profile status (logs/profile_status.json)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def partition_candidates(
    candidates: list[str], recorded: dict[str, dict], recheck: bool = False
) -> tuple[list[str], list[str], dict[str, str]]:
    """Decide what to do per candidate from the last recorded profile status.

    The profile check runs only for a platform never checked before (a new platform) or
    when ``recheck=True``. A recorded ``ready`` status launches straight away; a recorded
    non-ready status is reported from cache without touching the browser.

    Returns (ready_no_check, to_verify, blocked) where blocked maps platform -> reason.
    """
    ready: list[str] = []
    to_verify: list[str] = []
    blocked: dict[str, str] = {}
    for platform in candidates:
        info = recorded.get(platform)
        if recheck or not info:
            to_verify.append(platform)
            continue
        state = str(info.get("status", "unknown"))
        if state in READY_STATES:
            ready.append(platform)
        else:
            notes = info.get("notes") or []
            blocked[platform] = state + (f" ({notes[0]})" if notes else "")
    return ready, to_verify, blocked


def verify_profiles(platforms: list[str], send: bool = True) -> dict[str, dict]:
    """Verify (and populate with send=True) the candidate profiles; returns platform -> status dict."""
    if not platforms:
        return {}
    cmd = [sys.executable, "scripts/ops/profile_setup.py", "--platform", ",".join(platforms), "--json"]
    if send:
        cmd.append("--send")
    else:
        cmd.append("--verify-only")
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=600, check=False)
    out = proc.stdout or ""
    start = out.find("[")
    results: dict[str, dict] = {}
    if start != -1:
        try:
            for item in json.loads(out[start:]):
                results[str(item.get("platform", "")).lower()] = item
        except Exception:
            pass
    if not results:
        err_tail = " | ".join((proc.stderr or out).strip().splitlines()[-3:]) or f"exit {proc.returncode}"
        return {p: {"status": "error", "notes": [f"profile_setup failed: {err_tail[:180]}"]} for p in platforms}
    return results


def launch_supervisor(
    platform: str, remaining: int, never_skip: bool, day: str, skip_profile_check: bool = True
) -> Path:
    cmd = [
        sys.executable, "-u", "scripts/ops/supervise.py",
        "--platform", platform,
        "--target", str(remaining),
    ]
    if never_skip:
        cmd.append("--never-skip")
    if skip_profile_check:
        cmd.append("--skip-profile-check")
    log_path = ROOT / "logs" / "runs" / f"routine-{day.replace('-', '')}-{platform}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = log_path.open("a", encoding="utf-8")
    subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,  # detach from the cron/routine process group
    )
    return log_path


# --------------------------------------------------------------------------- main


def main() -> int:
    parser = argparse.ArgumentParser(description="Top up daily applications per platform.")
    parser.add_argument("--target", type=int, default=100, help="Daily submitted target per platform (default 100).")
    parser.add_argument("--platforms", default="all", help="Comma-separated platforms or 'all' (default all).")
    parser.add_argument("--status", action="store_true", help="Report only — never launch anything.")
    parser.add_argument("--skip-profile-check", action="store_true", help="Launch without verifying profiles (not recommended).")
    parser.add_argument("--recheck-profiles", action="store_true",
                        help="Force the profile check even for platforms with a recorded status.")
    parser.add_argument("--no-never-skip", action="store_true", help="Do not pass --never-skip to supervisors.")
    parser.add_argument("--multi-candidate", action="store_true", help="Evaluate enabled candidate_schedules cleanly via core.candidates.scheduler.")
    parser.add_argument("--data-dir", default=None, help="Private multi-candidate data directory (default: MK_DATA_DIR or ../mk-autoapply-data).")
    parser.add_argument("--browserless-discovery", action="store_true",
                        help="Run one browserless ATS-board discovery pass (dry-run unless --discovery-apply).")
    parser.add_argument("--discovery-apply", action="store_true", help="Ingest browserless discovery results into the shared catalog.")
    parser.add_argument("--discovery-distribute", action="store_true", help="Also distribute catalog jobs to eligible candidates (implies --discovery-apply).")
    parser.add_argument("--discovery-max-boards", type=int, default=None, help="Limit ATS boards for browserless discovery.")
    parser.add_argument("--discovery-titles", default="all", choices=["all", "ai"], help="Title scope for browserless discovery.")
    args = parser.parse_args()

    day = date.today().isoformat()
    if (ROOT / "STOP").exists():
        print(f"[routine] {day} — STOP file present, routine idle.")
        return 0

    if getattr(args, "multi_candidate", False):
        from core.candidates import CandidateRegistry, run_scheduler_tick

        reg = CandidateRegistry(data_dir=args.data_dir, repo_root=ROOT)
        tick_res = run_scheduler_tick(reg)
        print(json.dumps({"day": day, "scheduler_tick": tick_res}, indent=2))
        return 0

    if args.platforms.strip().lower() == "all":
        platforms = list(PLATFORMS)
    else:
        platforms = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]

    # Single routine at a time (the lock releases automatically when we exit).
    lock_fh = (ROOT / ".routine.lock").open("w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(f"[routine] {day} — another routine is already running; skipping this tick.")
        return 0
    lock_fh.write(str(os.getpid()))
    lock_fh.flush()

    counts = submitted_counts(ROOT / "applications.csv", day)
    running = parse_running_platforms(ps_snapshot())
    plan = plan_actions(counts, running, platforms, args.target)
    candidates = [p for p, action, _ in plan if action == "top_up"]

    launched: list[tuple[str, int, Path]] = []
    not_ready: dict[str, str] = {}
    blocked_report: dict[str, str] = {}

    if candidates and not args.status:
        exclude_line = exclude_ambiguous()
        ensure_chrome()
        if args.skip_profile_check:
            statuses: dict[str, dict] = {p: {"status": "ready"} for p in candidates}
        else:
            checkable, others = profile_checkable(candidates)
            statuses = {p: {"status": "not_applicable", "notes": ["no platform profile concept"]} for p in others}
            if checkable:
                recorded = load_recorded_status(ROOT / "logs" / "profile_status.json")
                ready_nc, to_verify, blocked = partition_candidates(
                    checkable, recorded, recheck=args.recheck_profiles
                )
                for p in ready_nc:
                    statuses[p] = {"status": "ready", "notes": ["recorded profile status — no re-check"]}
                for p, why in blocked.items():
                    statuses[p] = {"status": "not_ready", "notes": []}
                    blocked_report[p] = why
                if to_verify:
                    fresh = verify_profiles(to_verify, send=True)
                    # Transient failures (captcha interstitial / slow save) get one verify-only retry.
                    retry = [p for p in to_verify if fresh.get(p, {}).get("status") not in READY_STATES]
                    if retry:
                        again = verify_profiles(retry, send=False)
                        for p in retry:
                            if again.get(p):
                                fresh[p] = again[p]
                    statuses.update(fresh)
        for platform in candidates:
            info = statuses.get(platform) or {}
            state = str(info.get("status", "unknown"))
            if state in READY_STATES:
                remaining = dict((p, r) for p, _, r in plan)[platform]
                launched.append((platform, remaining, launch_supervisor(platform, remaining, not args.no_never_skip, day)))
            elif platform in blocked_report:
                not_ready[platform] = blocked_report[platform]
            else:
                notes = info.get("notes") or []
                not_ready[platform] = f"{state}" + (f" ({notes[0]})" if notes else "")
    else:
        exclude_line = ""

    hiringcafe_line = "" if args.status else run_hiringcafe_discovery()
    thehub_line = "" if args.status else run_thehub_discovery()

    browserless_line = ""
    if getattr(args, "browserless_discovery", False):
        if args.status:
            browserless_line = "skipped (--status report only)"
        else:
            try:
                from core.discovery.routine_step import run_browserless_discovery, summary_line

                rep = run_browserless_discovery(
                    root=ROOT,
                    data_root=args.data_dir,
                    apply=bool(args.discovery_apply or args.discovery_distribute),
                    distribute=bool(args.discovery_distribute),
                    max_boards=args.discovery_max_boards,
                    titles=args.discovery_titles,
                )
                browserless_line = summary_line(rep)
            except Exception as exc:  # noqa: BLE001 - discovery must never break the routine
                browserless_line = f"error: {str(exc)[:80]}"

    lines = [f"[routine] {day} {time.strftime('%H:%M')} target={args.target}/platform"]
    for platform, action, remaining in plan:
        have = counts.get(platform, 0)
        if action == "done":
            note = "target reached"
        elif action == "running":
            note = "runner already live"
        elif platform in not_ready:
            note = f"not ready: {not_ready[platform]}"
        elif args.status:
            note = f"would launch +{remaining}"
        elif any(p == platform for p, _, _ in launched):
            note = f"launched supervisor +{remaining}"
        else:
            note = "not launched"
        lines.append(f"  {platform:<13} {have:>4}/{args.target}  {note}")
    if exclude_line:
        lines.append(f"  [{exclude_line}]")
    if hiringcafe_line:
        lines.append(f"  hiringcafe    discovery: {hiringcafe_line}")
    if thehub_line:
        lines.append(f"  thehub        discovery: {thehub_line}")
    if browserless_line:
        lines.append(f"  browserless   discovery: {browserless_line}")
    report = "\n".join(lines)
    print(report)

    try:
        with (ROOT / "logs" / "routine.log").open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== {day} {time.strftime('%H:%M')} ===\n{report}\n")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
