"""Supervisor ↔ engine router integration (opt-in, default advisory-off).

The legacy supervisor starts workers without consulting the engine router. This module adds a
thin, *opt-in* gate so the operating mode / qualification model can be enforced at worker
launch time without changing default behaviour:

    MK_SUPERVISOR_ENGINE_ROUTING=1     enforce: block discovery/apply worker starts when the
                                       router has NO_COMPATIBLE_ENGINE for that workflow
    MK_SUPERVISOR_ROUTING_ADVISORY=1   record the router decision per worker start (no gating)

Decisions are appended (deduplicated) to ``<root>/logs/browser/supervisor_routing.jsonl`` so an
operator can compare what the router would choose with what the legacy path does. Both flags
default OFF — with neither set every function here is a no-op returning ``allowed=True``.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

TRUTHY = {"1", "true", "yes", "on"}

_LAST_SIG: dict[str, str] = {}


def routing_enabled() -> bool:
    return os.environ.get("MK_SUPERVISOR_ENGINE_ROUTING", "").strip().lower() in TRUTHY


def advisory_enabled() -> bool:
    return os.environ.get("MK_SUPERVISOR_ROUTING_ADVISORY", "").strip().lower() in TRUTHY


def routing_log_path(root: str | os.PathLike[str]) -> Path:
    return Path(root) / "logs" / "browser" / "supervisor_routing.jsonl"


def route_for_worker(root: str | os.PathLike[str], *, worker_kind: str, platform: str = "",
                     worker_id: str = "") -> dict[str, Any]:
    """Route decision for a worker start under the current browser operating mode."""
    from core.automation.capabilities import TASK_DISCOVER, TASK_PREPARE
    from core.automation.router import AutomationRouter

    router = AutomationRouter(config_root=Path(root))
    if worker_kind == "discovery":
        ctx: dict[str, Any] = {"platform": platform or "browserless", "browser_allowed": True,
                               "platform_api_available": True, "platform_driver_available": True}
        task = TASK_DISCOVER
        workflow = "discovery"
    else:
        ctx = {"platform": platform, "candidate_id": "supervisor", "workflow": "application_preparation",
               "browser_allowed": True, "platform_api_available": True, "platform_driver_available": True}
        task = TASK_PREPARE
        workflow = "application_preparation"
    ctx["workflow"] = workflow
    decision = router.route(task, ctx)
    return {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "worker_id": worker_id,
        "worker_kind": worker_kind,
        "platform": platform,
        "workflow": workflow,
        "engine": decision.engine,
        "mode": decision.mode,
        "allowed": not bool(decision.missing_capability),
        "missing_capability": decision.missing_capability,
        "recommended_action": decision.recommended_action,
        "reason": decision.reason[:400],
    }


def record_route(root: str | os.PathLike[str], info: dict[str, Any]) -> None:
    """Append a deduplicated decision line to the routing log (best-effort)."""
    if not info:
        return
    try:
        sig = "|".join(str(info.get(k) or "") for k in
                       ("worker_kind", "platform", "engine", "mode", "allowed", "missing_capability"))
        key = str(root)
        if _LAST_SIG.get(key) == sig:
            return
        _LAST_SIG[key] = sig
        path = routing_log_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(info, sort_keys=True) + "\n")
    except OSError:
        pass


def worker_gate(root: str | os.PathLike[str], *, worker_kind: str, platform: str = "",
                worker_id: str = "") -> tuple[bool, dict[str, Any]]:
    """Return (allowed, info). No-op unless a routing flag is set."""
    if not (routing_enabled() or advisory_enabled()):
        return True, {}
    info = route_for_worker(root, worker_kind=worker_kind, platform=platform, worker_id=worker_id)
    record_route(root, info)
    if routing_enabled() and not info.get("allowed", True):
        return False, info
    return True, info


def reset_dedupe() -> None:
    """Clear the per-root dedupe cache (tests / long-running config changes)."""
    _LAST_SIG.clear()
