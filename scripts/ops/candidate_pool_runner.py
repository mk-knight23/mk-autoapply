#!/usr/bin/env python3
"""Slot-managed multi-candidate apply runner (replaces ad-hoc shell loops).

For each tick it:

1. refreshes the browser-profile registry and validates ownership;
2. orders candidates by fairness (least recently granted first);
3. runs the shared live gates (allowlist, STOP/PAUSE, authorization, browser account
   identity, candidate profile readiness);
4. acquires a *heavy browser slot* from :class:`BrowserSlotPool` (bounded by the
   resource mode and live memory pressure — never more than 2 by default);
5. reclaims only TabManager-proven terminal/idle tabs for that candidate (never a
   protected or unknown tab);
6. runs ``scripts/run.py`` for that candidate under its own port/profile with a
   timeout, releases the slot, and records the outcome.

One blocked candidate never blocks the others: a candidate failing a gate is simply
reported with its reason and skipped for this tick.

Usage::

    .venv/bin/python scripts/ops/candidate_pool_runner.py --data-dir ~/mk-autoapply-data \\
        --candidates MK-0003 --limit 10 --rounds 1 --send
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.browser.profile_registry import BrowserProfileRegistry  # noqa: E402
from core.candidates import live_gate  # noqa: E402
from core.candidates.allowlist import load_allowlist  # noqa: E402
from core.orchestration import browser_pool  # noqa: E402


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tidy_tabs(data_dir: Path, candidate_id: str, port: int) -> dict:
    """Reclaim finished-batch tabs via TabManager policy (protected tabs are never closed).

    Between batches the candidate's execution lock is held and no run.py is active, so an
    unprotected ACTIVE/IDLE tab left by the previous batch cannot be in use — releasing it
    prevents "tab limit reached" on the next batch. Protected / submission-pending /
    manual-review tabs are left untouched.
    """
    try:
        from core.browser.tab_manager import get_tab_manager

        mgr = get_tab_manager(str(data_dir), port=int(port))
        closed = {"completed": 0, "abandoned": 0, "swept": 0, "reclaimed": 0}
        try:
            closed["completed"] = len(mgr.close_completed_tabs() or [])
        except Exception:  # noqa: BLE001
            pass
        try:
            closed["abandoned"] = len(mgr.close_abandoned_tabs() or [])
        except Exception:  # noqa: BLE001
            pass
        try:
            sweep = mgr.watchdog_sweep(apply=True) or {}
            closed["swept"] = len(sweep.get("closed") or []) if isinstance(sweep, dict) else int(sweep or 0)
        except Exception:  # noqa: BLE001
            pass
        try:
            for tab in mgr.list_tabs():
                if str(tab.get("state") or "").upper() not in ("ACTIVE", "IDLE", "BLANK"):
                    continue
                if tab.get("protected") or tab.get("submission_pending") or tab.get("manual_review"):
                    continue
                if mgr.close_tab(str(tab.get("tab_id") or ""), reason="between_batches"):
                    closed["reclaimed"] += 1
        except Exception:  # noqa: BLE001
            pass
        try:
            # Ghost records: the registry still counts a tab the browser no longer has a
            # target for (Chrome restarted, page closed via CDP, crash). They permanently
            # consume the per-candidate tab budget, so reconcile them to CLOSED. The record
            # (URL, timestamps) is kept for audit; submission_pending rows are never touched.
            from core.browser.tab_manager import cdp_list_targets

            live_targets = {str(t.get("id")) for t in cdp_list_targets(int(port)) if isinstance(t, dict)}
            if live_targets:
                for tab in mgr.list_tabs():
                    target_id = str(tab.get("target_id") or "")
                    if not target_id or target_id in live_targets:
                        continue
                    if tab.get("submission_pending"):
                        continue
                    if mgr.close_tab(str(tab.get("tab_id") or ""), reason="ghost_target", force=True):
                        closed["ghosts"] = int(closed.get("ghosts") or 0) + 1
        except Exception:  # noqa: BLE001
            pass
        return closed
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}


def run_once(args) -> dict:
    data_dir = Path(args.data_dir).resolve()
    reg = BrowserProfileRegistry(data_dir)
    reg.sync()
    reg.refresh_runtime()
    rows = {r["candidate_id"]: r for r in reg.rows()}

    allow = load_allowlist(data_dir)
    requested = [c.strip().upper() for c in (args.candidates or "").split(",") if c.strip()]
    if not requested:
        requested = sorted(cid for cid in rows if cid != "MK-0001")
    candidates = [cid for cid in requested if cid in rows]
    if allow is not None:
        candidates = [cid for cid in candidates if cid in allow]

    pool = browser_pool.BrowserSlotPool(data_dir)
    order = pool.fair_order(candidates)
    report: list[dict] = []

    for cid in order:
        row = rows[cid]
        entry: dict = {"candidate_id": cid, "started_at": _now()}
        if int(row.get("suspended") or 0):
            entry.update(dispatched=False, reason="suspended")
            report.append(entry)
            continue
        # candidate-level STOP/PAUSE files
        ws = Path(row["user_data_directory"]).parent
        if (ws / "STOP").exists() or (ws / "PAUSE").exists():
            entry.update(dispatched=False, reason="stop_or_pause_file")
            report.append(entry)
            continue
        blocking = reg.blocking_findings(cid)
        if blocking:
            entry.update(dispatched=False, reason="browser_validation:" + ",".join(f.code for f in blocking))
            report.append(entry)
            continue
        if args.send:
            from core.candidates import resolve_candidate_context

            ctx = resolve_candidate_context(cid, repo_root=ROOT_DIR, data_dir=data_dir)
            ok, reason = live_gate.live_gate(data_dir, ctx)
            if not ok:
                entry.update(dispatched=False, reason=reason)
                report.append(entry)
                continue

        lease = pool.acquire(cid, purpose="apply", timeout=args.slot_timeout)
        if lease is None:
            entry.update(dispatched=False, reason=f"no_slot(mode={pool.mode},pressure={pool.status().get('pressure_state')})")
            report.append(entry)
            continue
        try:
            lock_ok, lock_why = reg.acquire_execution_lock(cid, purpose="apply")
            if not lock_ok:
                entry.update(dispatched=False, reason=f"execution_lock:{lock_why}")
                report.append(entry)
                continue
            try:
                entry["slot"] = lease.slot
                entry["tabs"] = _tidy_tabs(data_dir, cid, int(row["cdp_port"]))
                cmd = [
                    sys.executable, "-u", str(ROOT_DIR / "scripts" / "run.py"),
                    "--candidate", cid, "--data-dir", str(data_dir),
                    "--config", str(ws / "campaign.yaml"),
                    "--platform", args.platform, "--limit", str(args.limit),
                ]
                if args.send:
                    cmd.append("--send")
                env = dict(os.environ)
                env.update({
                    "MK_CANDIDATE": cid,
                    "MK_CDP_PORT": str(row["cdp_port"]),
                    "MK_TAB_STATE_ROOT": str(data_dir),
                    "MK_APPLICATION_RESERVATIONS": "1" if args.reservations else env.get("MK_APPLICATION_RESERVATIONS", "0"),
                })
                started = time.time()
                proc = subprocess.run(cmd, cwd=str(ROOT_DIR), env=env, capture_output=True, text=True,
                                      timeout=args.timeout)
                tail = (proc.stdout or "").strip().splitlines()[-6:]
                entry.update(dispatched=True, returncode=proc.returncode, duration_s=round(time.time() - started, 1),
                             tail=tail)
                if proc.returncode != 0:
                    reg.bump(cid, failure_count=1)
                reg.record_runtime(cid, task=f"apply:{args.platform}", error="" if proc.returncode == 0 else f"rc={proc.returncode}")
            finally:
                reg.release_execution_lock(cid, only_pid=os.getpid())
        except subprocess.TimeoutExpired:
            entry.update(dispatched=True, returncode=None, reason="runner_timeout")
            reg.bump(cid, failure_count=1)
        finally:
            pool.release(lease)
        report.append(entry)
    return {"at": _now(), "mode": pool.mode, "pool": pool.status(), "results": report}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Slot-managed multi-candidate apply runner")
    parser.add_argument("--data-dir", default=str(Path.home() / "mk-autoapply-data"))
    parser.add_argument("--candidates", default="")
    parser.add_argument("--platform", default="ats")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--reservations", action="store_true", help="export MK_APPLICATION_RESERVATIONS=1")
    parser.add_argument("--slot-timeout", type=float, default=0.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    for round_index in range(1, max(1, args.rounds) + 1):
        result = run_once(args)
        result["round"] = round_index
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"== round {round_index}: mode={result['mode']} pressure={result['pool'].get('pressure_state')} ==")
            for item in result["results"]:
                status = f"rc={item.get('returncode')}" if item.get("dispatched") else "skipped"
                print(f"  {item['candidate_id']}: {status} {item.get('reason', '')} {item.get('duration_s', '')}")
                for line in item.get("tail", []):
                    print(f"      {line}")
        if not args.send and round_index < args.rounds:
            time.sleep(1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
