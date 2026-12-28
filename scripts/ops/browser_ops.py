#!/usr/bin/env python3
"""Operator CLI for the multi-candidate browser layer (single entry point).

Commands (all operate on one data root, default ``~/mk-autoapply-data``)::

    profiles                      browser profile registry + live validation findings
    validate                      blocking findings only (exit 1 when any candidate is unsafe)
    sessions                      per-candidate/per-portal session readiness matrix
    auth-check MK-0002            probe and record one candidate's mailbox identity
    memory                        measured host pressure + per-candidate browser trees
    tabs [MK-0002]                live tabs per candidate (urls redacted)
    mode [show|economy|balanced|maximum]
    pool                          slot pool + pressure state
    launch MK-0002 | stop MK-0002 | suspend MK-0002 | resume MK-0002
    pause MK-0002 | unpause MK-0002   (candidate-level PAUSE file, distinct from STOP)
    stop-all                      close every registered candidate browser (never personal Chrome)
    readiness                     gate/readiness summary per candidate
    health                        one JSON payload: registry + gates + pressure + pool
    queue                         pending queue sizes per candidate
    stats                         ledger statistics per candidate
    benchmark [--out PATH]        real browser runtime benchmark (synthetic profiles only)

Safety: every destructive action verifies process ownership first (the Chrome process
on a candidate's port must have been launched with that candidate's own
``--user-data-dir``). Nothing here edits authorization/consent or personal Chrome.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.browser.profile_registry import (  # noqa: E402
    BrowserProfileRegistry,
    OWNER_CANDIDATE_ID,
    cdp_pages,
    cdp_version,
    default_browser_executable,
    parse_ps,
    process_tree,
    tree_memory_mb,
)
from core.candidates import live_gate  # noqa: E402
from core.orchestration import browser_pool  # noqa: E402
from core.orchestration import resources as host_resources  # noqa: E402

DEFAULT_DATA_DIR = str(Path.home() / "mk-autoapply-data")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _registry(args) -> BrowserProfileRegistry:
    reg = BrowserProfileRegistry(args.data_dir)
    if not reg.rows():
        reg.sync()
    return reg


def _redact(url: str) -> str:
    """Keep scheme+host+path, drop query/fragment (session ids never printed)."""
    try:
        from urllib.parse import urlsplit

        parts = urlsplit(str(url or ""))
        return f"{parts.scheme}://{parts.netloc}{parts.path}"[:140] if parts.scheme else str(url)[:140]
    except Exception:  # noqa: BLE001
        return str(url)[:140]


# --------------------------------------------------------------------------- commands
def cmd_profiles(args) -> int:
    reg = _registry(args)
    rows = reg.refresh_runtime()
    findings = reg.validate_all()
    out = []
    for cid, row in rows.items():
        item = {
            "candidate_id": cid,
            "candidate_name": row.get("candidate_name"),
            "engine": row.get("browser_engine"),
            "mode": row.get("browser_mode"),
            "cdp_port": row.get("cdp_port"),
            "user_data_directory": row.get("user_data_directory"),
            "color": row.get("profile_color"),
            "status": row.get("browser_status"),
            "pid": row.get("browser_pid"),
            "memory_mb": row.get("memory_usage_mb"),
            "tabs": row.get("open_tabs"),
            "authentication_status": row.get("authentication_status"),
            "verified_account": row.get("verified_account_identity"),
            "suspended": bool(row.get("suspended")),
            "findings": [f.to_dict() for f in findings.get(cid, [])],
        }
        out.append(item)
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    print(f"{'candidate':10} {'port':5} {'status':10} {'pid':>7} {'mem_mb':>8} {'tabs':>4} {'auth':22} {'user_data'}")
    for item in out:
        print(f"{item['candidate_id']:10} {item['cdp_port']:<5} {item['status']:10} {str(item['pid'] or '-'):>7} "
              f"{item['memory_mb']:>8.0f} {item['tabs']:>4} {str(item['authentication_status']):22} {item['user_data_directory']}")
        for f in item["findings"]:
            print(f"    ! {f['severity']}: {f['code']} {f['detail']}")
    return 0


def cmd_validate(args) -> int:
    reg = _registry(args)
    findings = reg.validate_all()
    blocking = {cid: [f.to_dict() for f in items if f.blocks] for cid, items in findings.items()}
    blocking = {cid: items for cid, items in blocking.items() if items}
    if args.json:
        print(json.dumps(blocking, indent=2))
    elif not blocking:
        print("OK: no blocking browser-profile findings")
    else:
        for cid, items in blocking.items():
            print(f"{cid}: " + ", ".join(i["code"] for i in items))
    return 1 if blocking else 0


def cmd_sessions(args) -> int:
    from core.browser.session_matrix import build_matrix

    matrix = build_matrix(args.data_dir, probe=not args.no_probe)
    if args.json:
        print(json.dumps(matrix, indent=2))
        return 0
    for cid, row in matrix["candidates"].items():
        print(f"{cid} [{row.get('overall')}] port={row.get('cdp_port')} browser={row.get('browser_status')} "
              f"profile_complete={row.get('profile_complete')} missing={row.get('profile_missing')}")
        for portal, info in (row.get("portals") or {}).items():
            acct = f" ({info.get('account')})" if info.get("account") else ""
            print(f"    {portal:9} {info.get('status')}{acct}")
    return 0


def cmd_auth_check(args) -> int:
    from core.browser.session_matrix import candidate_email, probe_portal

    reg = _registry(args)
    row = reg.get(args.candidate_id)
    if not row:
        print(f"unknown candidate {args.candidate_id}", file=sys.stderr)
        return 2
    ws = Path(row["user_data_directory"]).parent
    expected = candidate_email(ws)
    result = probe_portal(int(row["cdp_port"]), "gmail", expected_email=expected)
    mapped = {
        "AUTHENTICATED": "authenticated",
        "ACCOUNT_MISMATCH": "account_mismatch",
        "LOGIN_REQUIRED": "sign_in_required",
        "VERIFICATION_REQUIRED": "verification_required",
        "BROWSER_READY": "browser_not_running",
    }.get(result["status"], "unverified")
    reg.record_identity(args.candidate_id, status=mapped, account=str(result.get("account") or ""), source="auth-check")
    print(json.dumps({"candidate_id": args.candidate_id, "expected_email": expected, **result, "recorded_status": mapped}, indent=2))
    return 0 if result["status"] == "AUTHENTICATED" else 1


def cmd_memory(args) -> int:
    reg = _registry(args)
    rows = reg.rows()
    ps = parse_ps()
    snap = browser_pool.sample_pressure()
    trees = []
    for row in rows:
        pid = ps["chrome_by_port"].get(int(row.get("cdp_port") or 0))
        if pid and row["candidate_id"] != OWNER_CANDIDATE_ID:
            trees.append({
                "candidate_id": row["candidate_id"],
                "pid": pid,
                "processes": len(process_tree(ps, pid)),
                "rss_mb": tree_memory_mb(ps, pid),
                "tabs": len(cdp_pages(int(row["cdp_port"]))),
            })
    payload = {"at": _now(), "pressure": snap.to_dict(), "candidate_browsers": trees,
               "candidate_browsers_total_mb": round(sum(t["rss_mb"] for t in trees), 1)}
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    p = payload["pressure"]
    print(f"pressure={p['state']} avail={p['available_memory_mb']:.0f}MB ({p['available_memory_pct']:.1f}%) "
          f"load/core={p['load_per_core']} swap={p['swap_used_mb']:.0f}MB growth={p['swap_growth_mb_per_min']}MB/min")
    for t in trees:
        print(f"  {t['candidate_id']} pid={t['pid']} procs={t['processes']} rss={t['rss_mb']:.0f}MB tabs={t['tabs']}")
    print(f"  total candidate browser trees: {payload['candidate_browsers_total_mb']:.0f} MB")
    return 0


def cmd_tabs(args) -> int:
    reg = _registry(args)
    cids = [args.candidate_id] if args.candidate_id else [r["candidate_id"] for r in reg.rows()]
    out = {}
    for cid in cids:
        row = reg.get(cid)
        if not row:
            continue
        port = int(row.get("cdp_port") or 0)
        pages = cdp_pages(port)
        out[cid] = {"port": port, "count": len(pages),
                    "tabs": [{"title": str(p.get("title") or "")[:70], "url": _redact(p.get("url", ""))} for p in pages]}
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        for cid, info in out.items():
            print(f"{cid} port={info['port']} tabs={info['count']}")
            for tab in info["tabs"]:
                print(f"    - {tab['url']}  | {tab['title']}")
    return 0


def cmd_mode(args) -> int:
    if args.value in (None, "", "show"):
        mode = browser_pool.load_mode(args.data_dir)
        print(json.dumps({"mode": mode, **browser_pool.RESOURCE_MODES[mode]}, indent=2))
        return 0
    payload = browser_pool.set_mode(args.data_dir, args.value)
    print(json.dumps({**payload, "config": browser_pool.RESOURCE_MODES[payload["mode"]]}, indent=2))
    return 0


def cmd_pool(args) -> int:
    pool = browser_pool.BrowserSlotPool(args.data_dir)
    pool.refresh_pressure()
    status = pool.status()
    if args.json:
        print(json.dumps(status, indent=2))
    else:
        print(f"mode={status['mode']} pressure={status['pressure_state']} cap={status['slot_cap']} active={status['active_slots']}")
        for lease in status["leases"]:
            print(f"  slot {lease['slot']}: {lease['candidate_id']} purpose={lease.get('purpose')} pid={lease.get('pid')}")
    return 0


def _ownership_verified(reg: BrowserProfileRegistry, cid: str) -> tuple[int | None, str]:
    """Return (pid, reason) for the candidate's Chrome, only if the process owns its profile."""
    row = reg.get(cid)
    if not row:
        return None, "unknown_candidate"
    port = int(row.get("cdp_port") or 0)
    ps = parse_ps()
    pid = ps["chrome_by_port"].get(port)
    if not pid:
        return None, "not_running"
    actual = str(ps["processes"].get(pid, {}).get("user_data_dir") or "")
    try:
        same = Path(actual).resolve() == Path(row["user_data_directory"]).resolve()
    except OSError:
        same = False
    if not same:
        return None, f"port_{port}_owned_by_other_profile"
    return pid, "ok"


_HARD_BLOCK_CODES = (
    "suspended", "duplicate_port", "duplicate_user_data_dir", "non_owner_default_port",
    "owner_profile_conflict", "user_data_symlink", "cdp_owned_by_other_profile", "pid_process_mismatch",
)


def cmd_launch(args) -> int:
    from core.common.browser import ensure_chrome_open

    reg = _registry(args)
    cid = args.candidate_id
    row = reg.get(cid)
    if not row:
        print(f"unknown candidate {cid}", file=sys.stderr)
        return 2
    hard = [f for f in reg.blocking_findings(cid) if f.code in _HARD_BLOCK_CODES]
    if hard:
        print(f"refusing launch for {cid}: " + ", ".join(f.code for f in hard), file=sys.stderr)
        return 2
    if not args.login_window:
        reg.assert_safe(cid)
    port = int(row["cdp_port"])
    initial = "https://accounts.google.com/" if args.login_window else None
    launched = ensure_chrome_open(profile_dir=row["user_data_directory"], port=port, initial_url=initial)
    reg.record_runtime(cid, status="running", task="awaiting_human_login" if args.login_window else (row.get("current_task") or ""))
    if launched:
        reg.bump(cid, restart_count=1)
    print(json.dumps({"candidate_id": cid, "port": port, "launched": bool(launched),
                      "login_window": bool(args.login_window), "pid": _ownership_verified(reg, cid)[0]}))
    return 0


def _stop_browser(reg: BrowserProfileRegistry, cid: str, *, dry_run: bool = False) -> dict:
    pid, why = _ownership_verified(reg, cid)
    if pid is None:
        reg.record_runtime(cid, status="stopped")
        return {"candidate_id": cid, "stopped": False, "reason": why}
    if dry_run:
        return {"candidate_id": cid, "stopped": False, "dry_run": True, "would_stop_pid": pid}
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError as exc:
        return {"candidate_id": cid, "stopped": False, "reason": type(exc).__name__}
    deadline = time.time() + 15
    while time.time() < deadline:
        ps = parse_ps()
        if int(pid) not in ps["processes"]:
            break
        time.sleep(0.4)
    reg.record_runtime(cid, status="stopped", pid=None, tabs=0, memory_mb=0.0)
    return {"candidate_id": cid, "stopped": True, "pid": pid}


def cmd_stop(args) -> int:
    reg = _registry(args)
    print(json.dumps(_stop_browser(reg, args.candidate_id, dry_run=args.dry_run), indent=2))
    return 0


def cmd_suspend(args) -> int:
    reg = _registry(args)
    reg.upsert(args.candidate_id, suspended=1)
    result = _stop_browser(reg, args.candidate_id)
    print(json.dumps({"suspended": True, **result}, indent=2))
    return 0


def cmd_resume(args) -> int:
    reg = _registry(args)
    reg.upsert(args.candidate_id, suspended=0)
    print(json.dumps({"candidate_id": args.candidate_id, "suspended": False}, indent=2))
    return 0


def _pause_file(reg: BrowserProfileRegistry, cid: str) -> Path:
    row = reg.get(cid) or {}
    return Path(row.get("user_data_directory") or "").parent / "PAUSE"


def cmd_pause(args) -> int:
    reg = _registry(args)
    path = _pause_file(reg, args.candidate_id)
    path.write_text(f"PAUSE requested {_now()} by browser_ops\n", encoding="utf-8")
    print(json.dumps({"candidate_id": args.candidate_id, "paused": True, "file": str(path)}))
    return 0


def cmd_unpause(args) -> int:
    reg = _registry(args)
    path = _pause_file(reg, args.candidate_id)
    existed = path.exists()
    if existed:
        path.unlink()
    print(json.dumps({"candidate_id": args.candidate_id, "paused": False, "removed": existed}))
    return 0


def cmd_stop_all(args) -> int:
    reg = _registry(args)
    results = []
    for row in reg.rows():
        cid = row["candidate_id"]
        if cid == OWNER_CANDIDATE_ID:
            continue
        if not Path(row.get("user_data_directory") or "").parent.is_dir():
            continue
        results.append(_stop_browser(reg, cid, dry_run=args.dry_run))
    print(json.dumps(results, indent=2))
    return 0


def cmd_readiness(args) -> int:
    reg = _registry(args)
    health = live_gate.health_payload(args.data_dir)
    matrix_path = Path(args.data_dir) / "logs" / "browser" / "session_matrix.json"
    matrix = {}
    if matrix_path.is_file():
        try:
            matrix = json.loads(matrix_path.read_text(encoding="utf-8")).get("candidates", {})
        except Exception:  # noqa: BLE001
            matrix = {}
    rows = []
    for row in reg.rows():
        cid = row["candidate_id"]
        h = health.get(cid, {})
        rows.append({
            "candidate_id": cid,
            "name": row.get("candidate_name"),
            "browser_status": row.get("browser_status"),
            "auth_status": row.get("authentication_status"),
            "verified_account": row.get("verified_account_identity"),
            "session_overall": (matrix.get(cid) or {}).get("overall", "UNKNOWN"),
            "readiness_blockers": h.get("readiness_blockers", []),
            "identity_blockers": h.get("live_identity_blockers", []),
            "live_allowed": h.get("live_allowed", False),
        })
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            print(f"{r['candidate_id']} live_allowed={r['live_allowed']} browser={r['browser_status']} auth={r['auth_status']} "
                  f"session={r['session_overall']}")
            if r["readiness_blockers"]:
                print(f"    readiness: {', '.join(r['readiness_blockers'])}")
            if r["identity_blockers"]:
                print(f"    identity: {', '.join(r['identity_blockers'])}")
    return 0


def cmd_health(args) -> int:
    reg = _registry(args)
    reg.refresh_runtime()
    pool = browser_pool.BrowserSlotPool(args.data_dir)
    pool.refresh_pressure()
    payload = {
        "at": _now(),
        "data_dir": str(Path(args.data_dir).resolve()),
        "pool": pool.status(),
        "pressure": browser_pool.sample_pressure().to_dict(),
        "gates": live_gate.health_payload(args.data_dir),
        "browser_validation": {cid: [f.to_dict() for f in items] for cid, items in reg.validate_all().items()},
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_queue(args) -> int:
    reg = _registry(args)
    out = {}
    for row in reg.rows():
        ws = Path(row["user_data_directory"]).parent
        queues = {}
        qdir = ws / "queues"
        if qdir.is_dir():
            for path in sorted(qdir.glob("*.jsonl")):
                try:
                    queues[path.name] = sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
                except OSError:
                    queues[path.name] = -1
        out[row["candidate_id"]] = queues
    print(json.dumps(out, indent=2))
    return 0


def cmd_stats(args) -> int:
    reg = _registry(args)
    today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    out = {}
    for row in reg.rows():
        ws = Path(row["user_data_directory"]).parent
        ledger = ws / "applications.csv"
        stats = {"rows": 0, "submitted": 0, "submitted_today": 0, "unknown": 0, "skipped": 0, "failed": 0,
                 "last_submitted_at": "", "companies_submitted": 0}
        companies: set[str] = set()
        if ledger.is_file():
            with ledger.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                for rec in csv.DictReader(handle):
                    stats["rows"] += 1
                    status = (rec.get("status") or "").strip().lower()
                    ts = str(rec.get("timestamp") or "")
                    if status == "submitted":
                        stats["submitted"] += 1
                        if ts[:10] == today:
                            stats["submitted_today"] += 1
                        if ts > stats["last_submitted_at"]:
                            stats["last_submitted_at"] = ts
                        company = str(rec.get("company") or "").strip().lower()
                        if company:
                            companies.add(company)
                    elif status in ("submission_unknown", "needs_review"):
                        stats["unknown"] += 1
                    elif status == "skipped":
                        stats["skipped"] += 1
                    elif status == "failed":
                        stats["failed"] += 1
            if ledger.stat().st_size > 500_000:  # legacy owner ledger: company set is a scan cost
                stats["companies_submitted"] = -1
            else:
                stats["companies_submitted"] = len(companies)
        out[row["candidate_id"]] = stats
    print(json.dumps(out, indent=2))
    return 0


def cmd_benchmark(args) -> int:
    from core.browser.bench_runtime import run_benchmark

    result = run_benchmark(out_path=args.out)
    print(json.dumps(result.get("summary", result), indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MK AutoApply multi-candidate browser operations")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    parser.add_argument("--json", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("profiles").set_defaults(func=cmd_profiles)
    sub.add_parser("validate").set_defaults(func=cmd_validate)
    p = sub.add_parser("sessions")
    p.add_argument("--no-probe", action="store_true")
    p.set_defaults(func=cmd_sessions)
    p = sub.add_parser("auth-check")
    p.add_argument("candidate_id")
    p.set_defaults(func=cmd_auth_check)
    sub.add_parser("memory").set_defaults(func=cmd_memory)
    p = sub.add_parser("tabs")
    p.add_argument("candidate_id", nargs="?")
    p.set_defaults(func=cmd_tabs)
    p = sub.add_parser("mode")
    p.add_argument("value", nargs="?")
    p.set_defaults(func=cmd_mode)
    sub.add_parser("pool").set_defaults(func=cmd_pool)
    p = sub.add_parser("launch")
    p.add_argument("candidate_id")
    p.add_argument("--login-window", action="store_true",
                   help="open the candidate's browser on the Google sign-in page for a human to fix the mailbox session")
    p.set_defaults(func=cmd_launch)
    p = sub.add_parser("stop")
    p.add_argument("candidate_id")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_stop)
    p = sub.add_parser("suspend")
    p.add_argument("candidate_id")
    p.set_defaults(func=cmd_suspend)
    p = sub.add_parser("resume")
    p.add_argument("candidate_id")
    p.set_defaults(func=cmd_resume)
    p = sub.add_parser("pause")
    p.add_argument("candidate_id")
    p.set_defaults(func=cmd_pause)
    p = sub.add_parser("unpause")
    p.add_argument("candidate_id")
    p.set_defaults(func=cmd_unpause)
    p = sub.add_parser("stop-all")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_stop_all)
    sub.add_parser("readiness").set_defaults(func=cmd_readiness)
    sub.add_parser("health").set_defaults(func=cmd_health)
    sub.add_parser("queue").set_defaults(func=cmd_queue)
    sub.add_parser("stats").set_defaults(func=cmd_stats)
    p = sub.add_parser("benchmark")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_benchmark)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
