"""Single-view live dashboard and file-based controls for the parallel campaign.

    python -m core.orchestration.dashboard            # one-shot table
    python -m core.orchestration.dashboard watch      # refresh every 5s
    python -m core.orchestration.dashboard pause|resume|stop
    python -m core.orchestration.dashboard worker <id> pause|resume|restart
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import socket
import subprocess
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from core.orchestration.ats_family import family_from_url
from core.orchestration.supervisor import pause_marker_path, state_path_for, stop_marker_path


def _provider_key(row: dict[str, str]) -> str:
    platform = (row.get("platform") or "").strip().lower()
    if platform == "ats":
        fam = family_from_url(row.get("url") or "")
        return f"ats:{fam}" if fam else "ats"
    return platform or "unknown"


def _iso(ts: float | None) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")


def load_state(state_path: Path) -> dict[str, Any]:
    try:
        return json.loads(state_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def summarize_ledger(ledger_path: str | Path, since_date: str) -> dict[str, Any]:
    """Today's ledger totals + per-provider/per-worker-key counts (streaming read)."""
    totals: Counter[str] = Counter()
    per_key: dict[str, Counter] = defaultdict(Counter)
    per_provider_submitted: Counter = Counter()
    path = Path(ledger_path)
    if path.exists():
        with path.open("r", encoding="utf-8", newline="", errors="replace") as fh:
            for row in csv.DictReader(fh):
                if not (row.get("timestamp") or "").startswith(since_date):
                    continue
                status = (row.get("status") or "").strip().lower() or "unknown"
                key = _provider_key(row)
                totals["rows"] += 1
                totals[status] += 1
                per_key[key][status] += 1
                per_key[key]["rows"] += 1
                if status == "submitted":
                    per_provider_submitted[key.split(":")[0]] += 1
    return {
        "totals": dict(totals),
        "per_key": {k: dict(v) for k, v in per_key.items()},
        "submitted_by_provider": dict(per_provider_submitted),
        "confirmed": totals.get("submitted", 0),
        "uncertain": totals.get("submission_unknown", 0),
        "skipped": totals.get("skipped", 0),
        "failed": totals.get("failed", 0),
    }


def _cdp_alive(port: int = 9222) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def system_health(cdp_port: int = 9222, state: dict[str, Any] | None = None) -> dict[str, Any]:
    pid = (state or {}).get("supervisor_pid")
    sup_alive = False
    if pid:
        try:
            os.kill(int(pid), 0)
            sup_alive = True
        except (OSError, ValueError):
            sup_alive = False
    chrome_procs = chrome_rss_kb = 0
    try:
        out = subprocess.run(["ps", "-axo", "rss=,command="], capture_output=True, text=True,
                             timeout=10).stdout
        for line in out.splitlines():
            if "Google Chrome" in line:
                chrome_procs += 1
                try:
                    chrome_rss_kb += int(line.split(None, 1)[0])
                except ValueError:
                    pass
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        load = os.getloadavg()
    except OSError:
        load = (0.0, 0.0, 0.0)
    return {
        "supervisor_alive": sup_alive,
        "browser_cdp": _cdp_alive(cdp_port),
        "cdp_port": cdp_port,
        "chrome_procs": chrome_procs,
        "chrome_rss_mb": round(chrome_rss_kb / 1024.0, 1),
        "load_1_5_15": [round(x, 2) for x in load],
    }


def _worker_key(worker: dict[str, Any]) -> str:
    if worker.get("platform") == "ats":
        wid = str(worker.get("id") or "")
        fam = wid.split("-", 1)[1] if "-" in wid else ""
        return f"ats:{fam}" if fam else "ats"
    return str(worker.get("platform") or "")


def _log_tail(worker: dict[str, Any], max_chars: int = 58) -> str:
    log = worker.get("log") or ""
    try:
        with open(log, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 2048))
            lines = [ln.strip() for ln in fh.read().decode("utf-8", "replace").splitlines() if ln.strip()]
        return (lines[-1] if lines else "")[:max_chars]
    except OSError:
        return ""


def render(
    state: dict[str, Any],
    ledger: dict[str, Any],
    health: dict[str, Any],
    *,
    root: Path,
    extra: dict[str, Any] | None = None,
) -> str:
    workers = state.get("workers") or {}
    running = [w for w in workers.values() if w.get("state") == "running"]
    apply_running = [w for w in running if w.get("kind") == "apply"]
    discovery_running = [w for w in running if w.get("kind") == "discovery"]
    conc = state.get("concurrency") or {}
    totals = ledger.get("totals") or {}
    since_iso = _iso(state.get("started_at"))
    started = state.get("started_at")
    apps_per_hour = "-"
    if started and time.time() > started:
        hours = max((time.time() - float(started)) / 3600.0, 1 / 60.0)
        apps_per_hour = f"{ledger.get('confirmed', 0) / hours:.1f}"
    lines = [
        "=== MK AUTOAPPLY — parallel campaign ===",
        f"candidate {state.get('candidate', '?')} | supervisor pid {state.get('supervisor_pid', '-')} "
        f"({'up' if health.get('supervisor_alive') else 'DOWN'}) | mode {state.get('mode', '?')} | "
        f"started {since_iso} | STOP {'YES' if stop_marker_path(root).exists() else 'no'} | "
        f"PAUSE {'YES' if pause_marker_path(root).exists() else 'no'}",
        f"workers {len(running)}/{len(workers)} running | apply tabs {len(apply_running)}/"
        f"{conc.get('application_tab_concurrency', '-')} | discovery {len(discovery_running)}/"
        f"{conc.get('discovery_concurrency', '-')} | CDP {health.get('cdp_port', '-')}: "
        f"{'up' if health.get('browser_cdp') else 'DOWN'} | load {health.get('load_1_5_15')} | "
        f"chrome procs {health.get('chrome_procs')} ({health.get('chrome_rss_mb')} MB)",
        f"ledger today: examined {totals.get('rows', 0)} | confirmed {ledger.get('confirmed', 0)} | "
        f"uncertain {ledger.get('uncertain', 0)} | failed {ledger.get('failed', 0)} | "
        f"skipped {ledger.get('skipped', 0)} | apps/h {apps_per_hour}",
        f"submitted by provider: {ledger.get('submitted_by_provider') or {}}",
    ]
    if extra:
        lines.append(f"extra: {extra}")
    lines.append("")
    header = f"{'WORKER':<24} {'STATE':<11} {'PID':>7} {'ATT':>3} {'CONF':>5} {'UNC':>4} {'RUN-ROWS':>8} {'TARGET':>6} {'ACTIVITY':>9}  LAST LINE"
    lines.append(header)
    for wid in sorted(workers):
        w = workers[wid]
        key = _worker_key(w)
        counts = (ledger.get("per_key") or {}).get(key, {})
        conf = counts.get("submitted", 0) if w.get("kind") == "apply" else "-"
        unc = counts.get("submission_unknown", 0) if w.get("kind") == "apply" else "-"
        rows_seen = counts.get("rows", 0)
        target = w.get("target")
        target_s = str(target) if target else "-"
        log_mtime = ""
        logp = w.get("log")
        try:
            log_mtime = _iso(os.path.getmtime(logp)) if logp and os.path.exists(logp) else "-"
        except OSError:
            log_mtime = "-"
        last = _log_tail(w)
        lines.append(
            f"{wid:<24} {str(w.get('state', '?')):<11} {str(w.get('pid') or '-'):>7} "
            f"{str(w.get('attempts', 0)):>3} {str(conf):>5} {str(unc):>4} {rows_seen:>8} "
            f"{target_s:>6} {log_mtime:>9}  {last}"
        )
    lines.append("")
    lines.append("controls: dashboard pause | resume | stop | worker <id> pause|resume|restart")
    return "\n".join(lines)


def control(root: Path | str, action: str, worker: str | None = None,
            state_dir: Path | str | None = None) -> str:
    root_path = Path(root)
    state_dir_path = Path(state_dir) if state_dir else root_path / "logs" / "orchestrator"
    workers_dir = state_dir_path / "workers"
    workers_dir.mkdir(parents=True, exist_ok=True)
    if action == "pause":
        pause_marker_path(root_path).write_text(f"paused {datetime.now().isoformat()}\n", encoding="utf-8")
        return "global PAUSE set"
    if action == "resume":
        try:
            pause_marker_path(root_path).unlink()
        except FileNotFoundError:
            pass
        return "global PAUSE cleared"
    if action == "stop":
        stop_marker_path(root_path).write_text(f"stopped {datetime.now().isoformat()}\n", encoding="utf-8")
        return "global STOP set (graceful)"
    if action in ("worker-pause", "worker-resume", "worker-restart", "worker-stop"):
        if not worker:
            raise SystemExit("worker id required")
        if action == "worker-pause":
            (workers_dir / f"{worker}.pause").write_text("pause\n", encoding="utf-8")
        elif action == "worker-resume":
            for suffix in ("pause", "stop", "restart"):
                try:
                    (workers_dir / f"{worker}.{suffix}").unlink()
                except FileNotFoundError:
                    pass
        elif action == "worker-restart":
            (workers_dir / f"{worker}.restart").write_text(str(time.time()), encoding="utf-8")
        elif action == "worker-stop":
            (workers_dir / f"{worker}.stop").write_text("stop\n", encoding="utf-8")
        return f"{action} {worker}"
    raise SystemExit(f"unknown action {action}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="orchestration.dashboard")
    ap.add_argument("--root", default=".")
    ap.add_argument("--ledger", default="applications.csv")
    ap.add_argument("--state", default="")
    ap.add_argument("--cdp-port", type=int, default=9222)
    ap.add_argument("--json", action="store_true", dest="as_json")
    ap.add_argument("--interval", type=float, default=5.0)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("show")
    sub.add_parser("watch")
    sub.add_parser("pause")
    sub.add_parser("resume")
    sub.add_parser("stop")
    w = sub.add_parser("worker")
    w.add_argument("worker_id")
    w.add_argument("action", choices=["pause", "resume", "restart", "stop"])
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    state_dir = root / "logs" / "orchestrator"
    state_file = Path(args.state) if args.state else state_path_for(state_dir)
    cmd = args.cmd or "show"

    if cmd == "worker":
        print(control(root, f"worker-{args.action}", args.worker_id))
        return 0
    if cmd in ("pause", "resume", "stop"):
        print(control(root, cmd))
        return 0

    def once() -> str:
        state = load_state(state_file)
        today = date.today().isoformat()
        ledger = summarize_ledger(root / args.ledger, today)
        health = system_health(args.cdp_port, state)
        return render(state, ledger, health, root=root)

    if cmd == "watch":
        try:
            while True:
                print("\033[2J\033[H" + once(), flush=True)
                time.sleep(max(0.5, args.interval))
        except KeyboardInterrupt:
            return 0
    if args.as_json:
        state = load_state(state_file)
        ledger = summarize_ledger(root / args.ledger, date.today().isoformat())
        print(json.dumps({"state": state, "ledger": ledger,
                          "health": system_health(args.cdp_port, state)}, indent=2))
        return 0
    print(once())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
