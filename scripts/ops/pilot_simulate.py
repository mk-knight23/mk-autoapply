#!/usr/bin/env python3
"""Five-candidate pilot simulation — synthetic, no browsers, no real applications.

Creates five synthetic candidates (MK-9001..MK-9005) in a throwaway data root, configures
dry-run schedules and drives `run_scheduler_tick` with a fake worker executor to verify:

  * all five independent workspaces/CDP ports/browser dirs are isolated,
  * fair LRU ordering,
  * per-candidate STOP and pause block only that candidate,
  * per-candidate daily caps,
  * crash recovery (one failing worker does not abort the tick),
  * the registry-wide tick lock,
  * concurrency never exceeds the two-heavy-worker budget (the tick runs workers serially),
  * resource usage of the scheduler process.

Nothing here launches Chrome, run.py, or touches the live/owner roots.

Usage: .venv/bin/python scripts/ops/pilot_simulate.py [--out FILE] [--candidates 5]
"""

from __future__ import annotations

import argparse
import csv
import json
import resource
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.candidates import CandidateRegistry, run_scheduler_tick  # noqa: E402


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_synthetic_root(root: Path, n: int = 5) -> tuple[CandidateRegistry, Path]:
    """Create a throwaway data root with n synthetic candidates and enabled dry-run schedules."""
    data_dir = root / "data"
    repo_root = root / "repo"
    repo_root.mkdir(parents=True, exist_ok=True)
    reg = CandidateRegistry(data_dir=data_dir, repo_root=repo_root)
    for i in range(1, n + 1):
        cid = f"MK-{9000 + i}"
        reg.create_candidate(
            candidate_id=cid,
            full_name=f"Synthetic Candidate {i}",
            email=f"sim{i}@example.invalid",
            profile={
                "fullName": f"Synthetic Candidate {i}",
                "email": f"sim{i}@example.invalid",
                "phone": "+91 90000 00000",
                "city": "Pune",
                "country": "India",
                "headline": "Synthetic Test Profile",
                "yearsOfExperience": "5",
                "targetRoles": ["Cloud Support Engineer", "AI Engineer"],
                "skills": ["Python", "SQL"],
                "experience": [{"company": "Synthetic Co", "title": "Engineer", "start": "2020", "end": "present"}],
                "education": [{"degree": "B.Tech", "field": "CS"}],
                "draft": True,
                "synthetic": True,
            },
            preferences={"target_roles": ["Cloud Support Engineer", "AI Engineer"], "daily_limit": 3, "synthetic": True},
            answers={"Are you authorized to work in India?": "Yes"},
            authorization={"status": "approved", "liveApplyAllowed": False, "candidateConsent": {"status": "synthetic-test"},
                           "ownerApprovedDailyCap": 3, "notes": "Synthetic simulation record — not a real candidate."},
            live_apply_allowed=False,
            daily_limit=3,
        )
        reg.upsert_schedule(
            cid, enabled=True, mode="dry_run", daily_limit=3, timezone_name="Asia/Kolkata",
            allowed_platforms=["ats"], start_hour=0, end_hour=23,
            working_days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        )
    return reg, repo_root


def _fake_worker(state: dict, delay: float = 0.01, fail_cid: str | None = None):
    """Return an executor that simulates a browser worker and tracks concurrency/isolation."""
    lock = threading.Lock()

    def execute(ctx, sched):
        with lock:
            state["active"] += 1
            state["peak_concurrent"] = max(state["peak_concurrent"], state["active"])
        try:
            if fail_cid and ctx.candidate_id == fail_cid:
                raise RuntimeError("simulated worker crash")
            time.sleep(delay)
            with lock:
                state["executed"].append({
                    "candidate_id": ctx.candidate_id,
                    "workspace": str(ctx.workspace_dir),
                    "browser_data": str(ctx.browser_data_dir),
                    "queues": str(ctx.queues_dir),
                    "evidence": str(ctx.evidence_dir),
                    "cdp_port": ctx.cdp_port,
                    "mode": str(sched.get("mode")),
                    "platforms": sched.get("allowed_platforms"),
                })
            return 0
        finally:
            with lock:
                state["active"] -= 1

    return execute


def run_simulation(candidates: int = 5, delay: float = 0.01) -> dict:
    result: dict = {"generated_at": _iso(), "synthetic_candidates": candidates, "scenarios": {}, "browser_processes_launched": 0}
    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="mk-pilot-sim-") as tmp:
        reg, repo_root = build_synthetic_root(Path(tmp), candidates)
        cids = [f"MK-{9000 + i}" for i in range(1, candidates + 1)]

        # ---- 1. isolation + concurrency budget (all five eligible)
        state: dict = {"active": 0, "peak_concurrent": 0, "executed": []}
        res = run_scheduler_tick(reg, executor=_fake_worker(state, delay))
        ports = {e["cdp_port"] for e in state["executed"]}
        workspaces = {e["workspace"] for e in state["executed"]}
        browser_dirs = {e["browser_data"] for e in state["executed"]}
        queues = {e["queues"] for e in state["executed"]}
        evidence = {e["evidence"] for e in state["executed"]}
        result["scenarios"]["five_eligible"] = {
            "executed": [e["candidate_id"] for e in state["executed"]],
            "results": res,
            "peak_concurrent_workers": state["peak_concurrent"],
            "within_two_worker_budget": state["peak_concurrent"] <= 2,
            "isolation": {
                "distinct_cdp_ports": len(ports) == candidates,
                "distinct_workspaces": len(workspaces) == candidates,
                "distinct_browser_data_dirs": len(browser_dirs) == candidates,
                "distinct_queue_dirs": len(queues) == candidates,
                "distinct_evidence_dirs": len(evidence) == candidates,
                "cdp_ports": sorted(ports),
            },
            "all_dry_run": all(e["mode"] == "dry_run" for e in state["executed"]),
        }

        # ---- 2. fair LRU ordering: make the last two candidates the least recently run
        with reg._connect() as conn:
            conn.execute("UPDATE candidate_schedules SET last_run_at = ? WHERE candidate_id IN (?, ?)", ("2026-01-01T00:00:00+00:00", cids[-2], cids[-1]))
            conn.execute("UPDATE candidate_schedules SET last_run_at = ? WHERE candidate_id NOT IN (?, ?)", (_iso(), cids[-2], cids[-1]))
            conn.commit()
        state = {"active": 0, "peak_concurrent": 0, "executed": []}
        run_scheduler_tick(reg, executor=_fake_worker(state, 0.001))
        order = [e["candidate_id"] for e in state["executed"]]
        result["scenarios"]["lru_order"] = {
            "order": order,
            "oldest_first": order[:2] == cids[-2:],
        }

        # ---- 3. independent STOP: only the third candidate is blocked
        stop_cid = cids[min(2, candidates - 1)]
        pause_cid = cids[min(3, candidates - 1)] if candidates > 3 else cids[-1]
        (reg.get_context(stop_cid).stop_file).write_text("simulated stop\n", encoding="utf-8")
        state = {"active": 0, "peak_concurrent": 0, "executed": []}
        res = run_scheduler_tick(reg, executor=_fake_worker(state, 0.001))
        skipped = {r["candidate_id"]: r.get("reason") for r in res if not r.get("executed")}
        result["scenarios"]["independent_stop"] = {
            "executed": [e["candidate_id"] for e in state["executed"]],
            "skipped": skipped,
            "only_stopped_candidate_blocked": skipped == {stop_cid: "stop_file_active"} and len(state["executed"]) == candidates - 1,
        }
        (reg.get_context(stop_cid).stop_file).unlink(missing_ok=True)

        # ---- 4. paused candidate is skipped, others still run
        reg.pause_candidate(pause_cid)
        state = {"active": 0, "peak_concurrent": 0, "executed": []}
        res = run_scheduler_tick(reg, executor=_fake_worker(state, 0.001))
        skipped = {r["candidate_id"]: r.get("reason") for r in res if not r.get("executed")}
        result["scenarios"]["paused_candidate"] = {"skipped": skipped, "others_executed": len(state["executed"]) == candidates - 1}
        reg.resume_candidate(pause_cid)

        # ---- 5. daily cap: MK-9001 already has 3 submissions today
        ctx1 = reg.get_context("MK-9001")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with ctx1.csv_path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            for i in range(3):
                writer.writerow([now, "ats", f"sim-{i}", "Sim Job", "Sim Co", "https://example.invalid/job", "submitted", "", ""])
        state = {"active": 0, "peak_concurrent": 0, "executed": []}
        res = run_scheduler_tick(reg, executor=_fake_worker(state, 0.001))
        skipped = {r["candidate_id"]: r.get("reason") for r in res if not r.get("executed")}
        result["scenarios"]["daily_limit"] = {"skipped": skipped, "limit_enforced": (skipped.get("MK-9001") or "").startswith("daily_limit_reached")}

        # ---- 6. crash recovery: a crashing worker does not abort the tick
        state = {"active": 0, "peak_concurrent": 0, "executed": []}
        fail_cid = cids[-1]
        res = run_scheduler_tick(reg, executor=_fake_worker(state, 0.001, fail_cid=fail_cid))
        crashed = [r for r in res if r["candidate_id"] == fail_cid]
        result["scenarios"]["crash_recovery"] = {
            "crashed_result": crashed,
            "other_candidates_executed": [e["candidate_id"] for e in state["executed"]],
            "tick_continued": bool(crashed and not crashed[0]["executed"] and len(state["executed"]) >= candidates - 2),
        }
        # clean the cap rows so the lock scenario has runnable work
        with ctx1.csv_path.open("w", encoding="utf-8", newline="") as handle:
            handle.write("timestamp,platform,job_id,title,company,url,status,reason,application_id\n")

        # ---- 7. registry-wide lock: an overlapping tick does not execute
        nested: list = []

        def slow(ctx, sched):
            nested.extend(run_scheduler_tick(reg, executor=lambda *_: 0))
            return 0

        run_scheduler_tick(reg, executor=slow)
        result["scenarios"]["tick_lock"] = {
            "nested_result": nested,
            "locked": bool(nested and nested[0].get("reason") == "scheduler_locked"),
        }

    result["wall_seconds"] = round(time.time() - t0, 2)
    rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["peak_rss_mb"] = round(rss_after / (1024 * 1024), 1) if sys.platform == "darwin" else round(rss_after / 1024, 1)
    result["rss_delta_mb"] = round((rss_after - rss_before) / (1024 * 1024), 1) if sys.platform == "darwin" else round((rss_after - rss_before) / 1024, 1)
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidates", type=int, default=5)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    result = run_simulation(candidates=args.candidates)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    ok = all([
        len(result["scenarios"]["five_eligible"]["executed"]) == args.candidates,
        result["scenarios"]["five_eligible"]["within_two_worker_budget"],
        all(result["scenarios"]["five_eligible"]["isolation"][k] for k in ("distinct_cdp_ports", "distinct_workspaces", "distinct_browser_data_dirs", "distinct_queue_dirs", "distinct_evidence_dirs")),
        result["scenarios"]["lru_order"]["oldest_first"],
        result["scenarios"]["independent_stop"]["only_stopped_candidate_blocked"],
        result["scenarios"]["paused_candidate"]["others_executed"],
        result["scenarios"]["daily_limit"]["limit_enforced"],
        result["scenarios"]["crash_recovery"]["tick_continued"],
        result["scenarios"]["tick_lock"]["locked"],
    ])
    print(json.dumps({
        "ok": ok,
        "candidates": args.candidates,
        "peak_concurrent_workers": result["scenarios"]["five_eligible"]["peak_concurrent_workers"],
        "isolation": result["scenarios"]["five_eligible"]["isolation"],
        "lru_oldest_first": result["scenarios"]["lru_order"]["oldest_first"],
        "independent_stop": result["scenarios"]["independent_stop"]["only_stopped_candidate_blocked"],
        "paused_isolated": result["scenarios"]["paused_candidate"]["others_executed"],
        "daily_limit_enforced": result["scenarios"]["daily_limit"]["limit_enforced"],
        "crash_recovery": result["scenarios"]["crash_recovery"]["tick_continued"],
        "tick_lock": result["scenarios"]["tick_lock"]["locked"],
        "wall_seconds": result["wall_seconds"],
        "peak_rss_mb": result["peak_rss_mb"],
    }, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
