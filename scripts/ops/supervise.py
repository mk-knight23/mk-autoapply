"""Keep a platform runner alive until it reaches its target.

The runners crash for reasons that are not worth chasing one at a time — a tab is
closed underneath Playwright, a page navigates mid-inspection, a CDP session drops.
Each crash currently ends the batch. This restarts it, with the queue ledger making a
restart safe: submitted jobs are marked, and ambiguous submits are excluded.

Stops when: the per-platform target is met, the STOP file appears, or attempts run out.

    .venv/bin/python scripts/supervise.py --platform ziprecruiter --target 100
    .venv/bin/python scripts/supervise.py --platform mygreenhouse --target 100 --max-attempts 20
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def submitted_today(platform: str, csv_path: Path) -> int:
    """Count today's confirmed submissions for a platform from the ledger."""
    if not csv_path.exists():
        return 0
    today = date.today().isoformat()
    n = 0
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if (row.get("timestamp") or "").startswith(today) and \
               (row.get("platform") or "").strip().lower() == platform and \
               (row.get("status") or "") == "submitted":
                n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True)
    ap.add_argument("--target", type=int, default=100)
    ap.add_argument("--max-attempts", type=int, default=15)
    ap.add_argument("--never-skip", action="store_true")
    ap.add_argument("--region", default="", help="Optional --region forwarded to scripts/run.py (e.g. IN).")
    ap.add_argument("--skip-profile-check", action="store_true",
                    help="Pass --skip-profile-check to run.py (profile already verified recently).")
    args = ap.parse_args()

    csv_path = ROOT / "applications.csv"
    started = submitted_today(args.platform, csv_path)
    print(f"[supervise:{args.platform}] baseline today={started} target={args.target}", flush=True)
    prev_done = 0

    for attempt in range(1, args.max_attempts + 1):
        if (ROOT / "STOP").exists():
            print(f"[supervise:{args.platform}] STOP file present — exiting.", flush=True)
            return 0
        # PAUSE holds the batch at the attempt boundary; removing the file resumes it.
        while (ROOT / "PAUSE").exists() and not (ROOT / "STOP").exists():
            print(f"[supervise:{args.platform}] PAUSE file present — waiting.", flush=True)
            time.sleep(10)

        done = submitted_today(args.platform, csv_path) - started
        if done >= args.target:
            print(f"[supervise:{args.platform}] target reached ({done}).", flush=True)
            return 0

        remaining = args.target - done
        cmd = [str(ROOT / ".venv" / "bin" / "python"), "-u", "scripts/run.py",
               "--platform", args.platform, "--send", "--target-sent", str(remaining)]
        if args.region:
            cmd.extend(["--region", args.region])
        if args.skip_profile_check:
            cmd.append("--skip-profile-check")
        env = {"MK_NEVER_SKIP": "1"} if args.never_skip else {}
        import os
        run_env = {**os.environ, **env}

        log = ROOT / "logs" / "runs" / f"sup-{args.platform}-{time.strftime('%H%M')}-{attempt}.log"
        print(f"[supervise:{args.platform}] attempt {attempt}: aiming for {remaining} more", flush=True)
        with log.open("w", encoding="utf-8") as fh:
            proc = subprocess.run(cmd, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT, env=run_env)

        done = submitted_today(args.platform, csv_path) - started
        print(f"[supervise:{args.platform}] attempt {attempt} exited {proc.returncode}; {done} submitted so far", flush=True)
        if done >= args.target:
            print(f"[supervise:{args.platform}] target reached ({done}).", flush=True)
            return 0
        # A platform-level block (Wellfound active-application cap, DataDome security check)
        # will not clear within seconds: re-launching immediately only hammers the site.
        # Back off to the next routine tick instead.
        try:
            log_text = log.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            log_text = ""
        if done <= prev_done and any(
            marker in log_text
            for marker in (
                "active-app cap reached",
                "wellfound security check — pausing",
                "security_check",
                "halted: indeed rate_limited",
                "indeed cooldown active",
                "you have been rate limited",
            )
        ):
            print(f"[supervise:{args.platform}] platform blocked (cap/security check) — backing off to next tick.", flush=True)
            return 0
        if proc.returncode == 0 and done <= prev_done and any(
            marker in log_text
            for marker in ("no pending wellfound jobs in queue", "overflow ats items are already completed")
        ):
            print(f"[supervise:{args.platform}] queue exhausted — stopping supervisor cleanly.", flush=True)
            return 0
        prev_done = done
        time.sleep(20)

    print(f"[supervise:{args.platform}] attempts exhausted.", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
