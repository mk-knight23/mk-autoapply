"""Hygiene for lightweight engine processes (P4: lifecycle / cleanup / recovery).

Lightweight engines (Lightpanda/Obscura/Moli) are launched per discovery request and normally
shut down in ``finally``. This module covers the failure paths:

  * **inspect_engines()** — managed engine processes from the shared registry (age, RSS, CDP
    health, eligibility for idle shutdown) plus orphan engine binaries running outside the
    registry;
  * **cleanup_engines(apply=False)** — dry-run by default; with ``apply=True`` gracefully
    shuts down managed engines older than ``idle_timeout_min`` (they are idle/leaked by then —
    every provider request is short-lived) and optionally terminates verified orphans.

Safety: only processes owned by ``BrowserProcessManager`` or orphans whose command line
contains the MK engine evaluation directory and an engine binary name are touched. Personal
Chrome, candidate Chrome profiles and unrelated processes are never signalled.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from core.automation.engines.process_manager import (
    BrowserProcessManager,
    _pid_alive,
    engine_dir,
    process_tree_rss_mb,
)

DEFAULT_IDLE_TIMEOUT_MIN = 10


@dataclass
class EngineProcessInfo:
    name: str
    pid: int
    port: int
    age_sec: float
    rss_mb: float
    alive: bool
    cdp_ready: bool
    eligible_for_shutdown: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inspect_engines(
    manager: BrowserProcessManager | None = None,
    *,
    idle_timeout_min: float = DEFAULT_IDLE_TIMEOUT_MIN,
    now: float | None = None,
) -> dict[str, Any]:
    """Report managed engine processes, idle-eligible ones and orphan engine binaries."""
    mgr = manager or BrowserProcessManager()
    now_ts = time.time() if now is None else float(now)
    managed: list[dict[str, Any]] = []
    for proc in mgr.list_processes(prune_dead=True):
        alive = _pid_alive(proc.pid, proc.start_token)
        health = mgr.health(proc) if alive else {"cdp_ready": False, "rss_mb": 0.0}
        age = max(0.0, now_ts - float(proc.started_at))
        rss = float(health.get("rss_mb", 0.0) or process_tree_rss_mb(proc.pid))
        eligible = bool(alive and age >= max(0.0, float(idle_timeout_min)) * 60.0)
        managed.append(
            EngineProcessInfo(
                name=proc.name,
                pid=int(proc.pid),
                port=int(proc.port),
                age_sec=round(age, 1),
                rss_mb=round(rss, 2),
                alive=alive,
                cdp_ready=bool(health.get("cdp_ready", False)),
                eligible_for_shutdown=eligible,
            ).to_dict()
        )
    orphans = mgr.find_orphans()
    return {
        "managed": managed,
        "managed_count": len(managed),
        "eligible_pids": [m["pid"] for m in managed if m["eligible_for_shutdown"]],
        "orphans": orphans,
        "orphan_count": len(orphans),
        "idle_timeout_min": float(idle_timeout_min),
        "engine_dir": str(engine_dir()),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def _terminate_orphans(orphans: list[dict[str, Any]], manager: BrowserProcessManager) -> list[int]:
    """Terminate verified engine orphans (cmdline under engine dir + engine binary name)."""
    killed: list[int] = []
    root = str(engine_dir())
    try:
        import psutil
    except Exception:
        return killed
    for row in orphans:
        pid = int(row.get("pid", 0) or 0)
        if pid <= 0:
            continue
        try:
            proc = psutil.Process(pid)
            cmdline = " ".join(proc.cmdline() or [])
        except Exception:
            continue
        if root and root in cmdline and any(b in cmdline for b in ("lightpanda", "obscura", "moli")):
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
                killed.append(pid)
            except Exception:
                continue
    return killed


def cleanup_engines(
    *,
    apply: bool = False,
    idle_timeout_min: float = DEFAULT_IDLE_TIMEOUT_MIN,
    manager: BrowserProcessManager | None = None,
    kill_orphans: bool = False,
) -> dict[str, Any]:
    """Dry-run by default; with ``apply=True`` shut down idle-eligible managed engines."""
    mgr = manager or BrowserProcessManager()
    report = inspect_engines(mgr, idle_timeout_min=idle_timeout_min)
    report["apply"] = bool(apply)
    report["shutdown"] = []
    report["killed_orphans"] = []
    if not apply:
        report["dry_run"] = True
        return report
    eligible = set(report["eligible_pids"])
    for proc in mgr.list_processes(prune_dead=True):
        if int(proc.pid) in eligible:
            report["shutdown"].append(mgr.shutdown(proc))
    if kill_orphans:
        report["killed_orphans"] = _terminate_orphans(report["orphans"], mgr)
    report["managed_after"] = len(mgr.list_processes(prune_dead=True))
    return report
