"""Administrative CLI for lightweight browser engines.

Commands (all read-only except ``promote``/``demote``/``shutdown``/``cleanup``):
    list        installed engines, pinned versions, qualification state
    health      live managed engine processes (owner pid/port/rss/cpu)
    orphans     engine-binary processes not owned by the manager
    shutdown    gracefully stop all managed engine processes
    cleanup     stop managed processes and report orphans (``--kill-orphans`` to remove)
    promote     mark an engine as benchmark-qualified (writes qualification file)
    demote      revoke qualification (engine returns to benchmark_required)
    route       show the discovery / application route decision for a task kind
    benchmark   run the reproducible local engine benchmark (delegates to bench_engines)

Usage:
    .venv/bin/python scripts/ops/engine_admin.py list
    .venv/bin/python scripts/ops/engine_admin.py route discover
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.automation.engines.process_manager import (  # noqa: E402
    BrowserProcessManager,
    engine_dir,
    resolve_engine_binary,
)
from core.automation.registry import EngineRegistry, engine_qualification  # noqa: E402

PINNED = {"lightpanda": "1.0.10", "obscura": "0.2.9", "moli": "1.1.35", "firefox": "playwright", "webkit": "playwright",
          "playwright_chromium": "playwright-chromium"}


def qualification_path() -> Path:
    return Path(
        os.environ.get("MK_ENGINE_QUALIFICATION")
        or (Path.home() / ".mk-autoapply-eval" / "state" / "qualification.json")
    )


def cmd_list(_: argparse.Namespace) -> int:
    from core.automation.engine_inventory import engine_rows

    rows = engine_rows()
    engines = []
    for row in rows:
        if row["name"] not in PINNED and row["name"] not in {"playwright_native", "playwright_cdp", "playwright_chromium"}:
            continue
        engines.append({
            "engine": row["name"],
            "family": row["family"],
            "pinned_version": PINNED.get(row["name"], ""),
            "installed": row["installed"],
            "enabled": row["enabled"],
            "available": row["available"],
            "qualification": row["qualification"],
            "scope": row["scope"],
            "reason": row["reason"],
            "discovery_allowed": bool(row["available"]) and row["qualification"] in {
                "DISCOVERY_ONLY", "INSPECTION_ONLY", "FORM_PREPARATION", "APPLICATION_QUALIFIED", "FIXTURE_QUALIFIED"},
            "application_allowed": row["qualification"] in {"APPLICATION_QUALIFIED", "FORM_PREPARATION"},
            "tasks_processed": row["tasksProcessed"],
        })
    out = {
        "engine_dir": str(engine_dir()),
        "qualification_file": str(qualification_path()),
        "engines": engines,
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_health(_: argparse.Namespace) -> int:
    mgr = BrowserProcessManager()
    procs = mgr.list_processes()
    print(json.dumps({"managed": [mgr.health(p) for p in procs]}, indent=2))
    return 0


def cmd_orphans(_: argparse.Namespace) -> int:
    mgr = BrowserProcessManager()
    print(json.dumps({"orphans": mgr.find_orphans()}, indent=2))
    return 0


def cmd_shutdown(_: argparse.Namespace) -> int:
    mgr = BrowserProcessManager()
    print(json.dumps({"shutdown": mgr.shutdown_all()}, indent=2))
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    mgr = BrowserProcessManager()
    managed = mgr.shutdown_all()
    orphans = mgr.find_orphans()
    killed = []
    if args.kill_orphans:
        import psutil

        for row in orphans:
            try:
                proc = psutil.Process(int(row["pid"]))
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
                killed.append(row["pid"])
            except Exception:
                continue
    print(json.dumps({"shutdown": managed, "orphans": orphans, "killed_orphans": killed}, indent=2))
    return 0


def _write_qualification(updates: dict[str, dict]) -> None:
    path = qualification_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            existing = {}
    except Exception:
        existing = {}
    for name, entry in updates.items():
        if entry is None:
            existing.pop(name, None)
        else:
            existing[name] = entry
    path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def cmd_promote(args: argparse.Namespace) -> int:
    if args.engine not in PINNED:
        print("unknown engine", args.engine, file=sys.stderr)
        return 2
    version = args.version or PINNED[args.engine]
    scope = getattr(args, "scope", "") or "discovery_only"
    _write_qualification(
        {
            args.engine: {
                "status": "promoted",
                "version": version,
                "scope": scope,
                "promoted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "evidence": args.evidence or "",
            }
        }
    )
    print(json.dumps({"promoted": args.engine, "version": version, "scope": scope,
                      "file": str(qualification_path())}, indent=2))
    return 0


def cmd_demote(args: argparse.Namespace) -> int:
    _write_qualification({args.engine: None})
    print(json.dumps({"demoted": args.engine, "file": str(qualification_path())}, indent=2))
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    from core.automation.capabilities import TASK_DISCOVER, TASK_PREPARE, TASK_SUBMIT
    from core.automation.router import AutomationRouter

    kinds = {"discover": TASK_DISCOVER, "prepare": TASK_PREPARE, "submit": TASK_SUBMIT}
    kind = kinds[args.task]
    router = AutomationRouter(engines=EngineRegistry())
    decision = router.route(kind, {"candidate_id": args.candidate_id, "live_submission_allowed": False})
    print(json.dumps(decision.to_dict(), indent=2))
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    import subprocess

    script = ROOT_DIR / "scripts" / "ops" / "bench_engines.py"
    cmd = [sys.executable, str(script), "--out", args.out]
    return subprocess.call(cmd)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("health").set_defaults(fn=cmd_health)
    sub.add_parser("orphans").set_defaults(fn=cmd_orphans)
    sub.add_parser("shutdown").set_defaults(fn=cmd_shutdown)
    p = sub.add_parser("cleanup")
    p.add_argument("--kill-orphans", action="store_true")
    p.set_defaults(fn=cmd_cleanup)
    p = sub.add_parser("promote")
    p.add_argument("engine", choices=sorted(PINNED))
    p.add_argument("--version", default="")
    p.add_argument("--scope", default="discovery_only",
                   choices=["discovery_only", "inspection_only", "form_preparation",
                            "application_qualified", "fixture_qualified"])
    p.add_argument("--evidence", default="")
    p.set_defaults(fn=cmd_promote)
    p = sub.add_parser("demote")
    p.add_argument("engine", choices=sorted(PINNED))
    p.set_defaults(fn=cmd_demote)
    p = sub.add_parser("route")
    p.add_argument("task", choices=["discover", "prepare", "submit"])
    p.add_argument("--candidate-id", default="")
    p.set_defaults(fn=cmd_route)
    p = sub.add_parser("benchmark")
    p.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "engine_bench.json"))
    p.set_defaults(fn=cmd_benchmark)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
