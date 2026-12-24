"""Browser Intelligence payload for the MK AutoApply dashboard.

Composes read-only runtime facts for the dashboard's "Browser Intel" tab:

  * engines       — engine catalog rows from ``EngineRegistry`` (installed/available/reason,
                    discovery/application capability, kind, isolation) + pinned versions
  * governor      — resource-governor state, snapshot metrics and computed limits
  * enginesRunning— managed lightweight engine processes (age/RSS/CDP health) + orphan count
  * benchmark     — compact summary of ``docs/bench/engine_bench.json`` when present
  * reviewQueue   — verification-ledger pending reconciliation rows (sanitized URLs, no
                    personal data, no answer values)
  * maintenance   — latest maintenance tick engine-hygiene summary when present

Privacy: only aggregate / process / engine metadata is exposed. Candidate answers,
profile values and URL query strings are never included. Every section is wrapped so a
missing file or broken optional dependency never breaks the dashboard payload.
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT_DIR = Path(__file__).resolve().parents[2]

PINNED_ENGINE_VERSIONS = {
    "lightpanda": "1.0.10",
    "obscura": "0.2.9",
    "moli": "1.1.35",
}


def _sanitize_url(url: str) -> str:
    """Drop query/fragment; keep scheme://host/path truncated to 200 chars."""
    try:
        parts = urlsplit(str(url or ""))
        if not parts.scheme or not parts.netloc:
            return str(url or "")[:120]
        return f"{parts.scheme}://{parts.netloc}{parts.path}"[:200]
    except Exception:
        return ""


def _sanitize_reason(reason: str) -> str:
    """Never leak absolute private paths in the dashboard payload (keep basenames only)."""
    text = str(reason or "")
    if "/" not in text:
        return text[:160]
    parts = []
    for token in text.split():
        if "/" in token:
            token = token.rstrip(")").rsplit("/", 1)[-1]
        parts.append(token)
    return " ".join(parts)[:160]


def build_engines() -> list[dict[str, Any]]:
    try:
        from core.automation.registry import EngineRegistry

        rows = EngineRegistry().describe_all()
    except Exception:  # noqa: BLE001 - optional section
        return []
    out: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: str(r.get("name") or "")):
        caps = row.get("capabilities") or {}
        name = str(row.get("name") or "")
        out.append(
            {
                "name": name,
                "kind": str(caps.get("kind") or ""),
                "installed": bool(row.get("installed")),
                "available": bool(row.get("available")),
                "reason": _sanitize_reason(row.get("reason") or ""),
                "discovery": bool(caps.get("discovery")),
                "application": bool(caps.get("application")),
                "requiresBrowser": bool(caps.get("requires_browser")),
                "requiresAuth": bool(caps.get("requires_auth")),
                "isolation": str(caps.get("isolation") or ""),
                "notes": str(caps.get("notes") or "")[:200],
                "pinnedVersion": PINNED_ENGINE_VERSIONS.get(name, ""),
            }
        )
    return out


def build_governor(root: Path | None = None) -> dict[str, Any]:
    try:
        from core.orchestration.config import ExecutionConfig
        from core.orchestration.resources import ResourceGovernor

        cfg_raw: dict[str, Any] = {}
        cfg_path = (Path(root) if root else ROOT_DIR) / "config.yaml"
        if cfg_path.is_file():
            try:
                import yaml

                cfg_raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            except Exception:
                cfg_raw = {}
        exe = ExecutionConfig.from_config(cfg_raw if isinstance(cfg_raw, dict) else {})
        gov = ResourceGovernor.from_execution(exe)
        state = gov.sample(force=True)
        snap = gov.snapshot
        try:
            engine_base = max(1, int(os.environ.get("MK_LIGHTWEIGHT_MAX_CONCURRENT", "2") or 2))
        except ValueError:
            engine_base = 2
        return {
            "state": state,
            "lastReading": getattr(gov, "_last_reading", state),
            "thresholds": {
                "pollIntervalSec": exe.resource_poll_interval_sec,
                "automationMemorySoftMb": exe.automation_memory_soft_limit_mb,
                "automationMemoryHardMb": exe.automation_memory_hard_limit_mb,
                "recoveryStableSamples": exe.resource_recovery_stable_samples,
            },
            "snapshot": {
                "availableMemoryPct": round(float(snap.available_memory_pct), 1),
                "availableMemoryMb": round(float(snap.available_memory_mb), 0),
                "totalMemoryMb": round(float(snap.total_memory_mb), 0),
                "loadPerCore": round(float(snap.load_per_core), 2),
                "automationRssMb": round(float(snap.automation_rss_mb), 1),
                "automationProcesses": int(snap.automation_processes),
                "source": str(getattr(snap, "source", "") or ""),
            },
            "bases": {
                "apply": exe.application_tab_concurrency,
                "discovery": exe.discovery_concurrency,
                "engine": engine_base,
            },
            "limits": {
                "apply": gov.apply_limit(exe.application_tab_concurrency),
                "discovery": gov.discovery_limit(exe.discovery_concurrency),
                "engine": gov.engine_limit(engine_base),
            },
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}


def build_engines_running() -> dict[str, Any]:
    try:
        from core.orchestration.engine_hygiene import inspect_engines

        rep = inspect_engines(idle_timeout_min=10)
        return {
            "managed": [
                {
                    "name": str(m.get("name") or ""),
                    "pid": int(m.get("pid") or 0),
                    "port": int(m.get("port") or 0),
                    "ageSec": float(m.get("age_sec") or 0.0),
                    "rssMb": float(m.get("rss_mb") or 0.0),
                    "cdpReady": bool(m.get("cdp_ready")),
                    "eligibleForShutdown": bool(m.get("eligible_for_shutdown")),
                }
                for m in (rep.get("managed") or [])
            ],
            "managedCount": int(rep.get("managed_count") or 0),
            "eligibleCount": len(rep.get("eligible_pids") or []),
            "orphanCount": int(rep.get("orphan_count") or 0),
            "orphanPids": [int(o.get("pid") or 0) for o in (rep.get("orphans") or []) if o.get("pid")],
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__, "managed": [], "managedCount": 0, "orphanCount": 0}


def build_benchmark(root: Path | None = None, bench_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(bench_path) if bench_path else (Path(root) if root else ROOT_DIR) / "docs" / "bench" / "engine_bench.json"
    if not path.is_file():
        return {"available": False, "source": str(path)}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"available": False, "source": str(path)}
    rows: list[dict[str, Any]] = []
    for name, engine in sorted((data.get("engines") or {}).items()):
        if not isinstance(engine, dict):
            continue
        workers = engine.get("workers") or {}
        worker_rows = []
        for key, w in sorted(workers.items()):
            if not isinstance(w, dict):
                continue
            worker_rows.append(
                {
                    "label": str(key).replace("workers_", "") + "w",
                    "aggregateRssMb": float(w.get("aggregate_rss_mb") or 0.0),
                    "loadsOk": int(w.get("loads_ok") or 0),
                    "loadsExpected": int(w.get("loads_expected") or 0),
                }
            )
        rows.append(
            {
                "name": name,
                "status": str(engine.get("status") or ""),
                "scorePct": float(engine.get("score_pct") or 0.0),
                "workloadsPassed": int(engine.get("workloads_passed") or 0),
                "workloadsTotal": int(engine.get("workloads_total") or 0),
                "idleRssMb": engine.get("idle_rss_mb"),
                "peakRssMb": engine.get("peak_rss_mb"),
                "launchSec": engine.get("launch_sec"),
                "shutdownSec": (engine.get("shutdown") or {}).get("shutdown_sec")
                if isinstance(engine.get("shutdown"), dict) else None,
                "orphanAfterShutdown": bool(engine.get("orphan_after_shutdown")),
                "cpuSecondsUsed": engine.get("cpu_seconds_used"),
                "workers": worker_rows,
            }
        )
    return {
        "available": True,
        "source": str(path),
        "generatedAt": str(data.get("generated_at") or ""),
        "repeats": int(data.get("repeats") or 0),
        "orphansAfterRun": len(data.get("orphans_after_run") or []),
        "engines": rows,
    }


def build_review_queue(root: Path | None = None, ledger_dir: str | Path | None = None) -> dict[str, Any]:
    base = Path(ledger_dir) if ledger_dir else Path(
        os.environ.get("MK_VERIFICATION_DIR") or ((Path(root) if root else ROOT_DIR) / "logs" / "verification")
    )
    try:
        from core.verification import ledger as vledger

        intents, outcomes = vledger.read_ledger(base)
        pending = vledger.pending_reconciliation(base)
        latest: dict[str, str] = {}
        for row in outcomes:
            aid = str(row.get("attempt_id") or "")
            if aid:
                latest[aid] = str(row.get("state") or "")
        counts = Counter(latest.values())
        rows = []
        for row in pending[:50]:
            rows.append(
                {
                    "attemptId": str(row.get("attempt_id") or ""),
                    "url": _sanitize_url(str(row.get("url") or "")),
                    "platform": str(row.get("platform") or ""),
                    "state": str(row.get("state") or ""),
                    "at": row.get("at"),
                }
            )
        return {
            "ledgerDir": str(base),
            "enabled": bool(vledger and base.is_dir() and (base / "intents.jsonl").is_file()),
            "intents": len(intents),
            "outcomes": len(outcomes),
            "pendingCount": len(pending),
            "states": dict(counts),
            "rows": rows,
        }
    except Exception:  # noqa: BLE001
        return {"ledgerDir": str(base), "enabled": False, "intents": 0, "outcomes": 0,
                "pendingCount": 0, "states": {}, "rows": []}


def build_maintenance(root: Path | None = None) -> dict[str, Any]:
    base = (Path(root) if root else ROOT_DIR) / "logs" / "maintenance"
    files = sorted(base.glob("maintenance-*.json")) if base.is_dir() else []
    if not files:
        return {"available": False}
    latest = files[-1]
    try:
        data = json.loads(latest.read_text(encoding="utf-8"))
    except Exception:
        return {"available": False}
    engines = data.get("engines") if isinstance(data.get("engines"), dict) else {}
    return {
        "available": True,
        "file": latest.name,
        "timestamp": str(data.get("timestamp") or ""),
        "apply": bool(data.get("apply")),
        "engines": {
            "managed": engines.get("managed_count"),
            "orphans": engines.get("orphan_count"),
            "shutdown": len(engines.get("shutdown") or []),
        },
    }


def build_engine_management(root: str | Path | None = None) -> dict[str, Any]:
    """Engine management payload: operating mode, per-engine controls, alerts, measured usage."""
    root_path = Path(root) if root else ROOT_DIR
    try:
        from core.automation import browser_config as bc
        from core.automation.engine_inventory import engine_rows

        cfg = bc.load_browser_config(root_path)
        rows = engine_rows(root_path, config=cfg)
    except Exception as exc:  # noqa: BLE001 - optional section
        return {"error": type(exc).__name__, "engines": [], "modes": []}
    alerts: list[dict[str, str]] = []
    try:
        from core.browser.tab_manager import TabManager

        mgr = TabManager(root_path)
        recovery = mgr.registry_recovery()
        if recovery.get("needs_repair"):
            alerts.append({"kind": "tab_registry_corrupted", "severity": "high",
                           "detail": "tab registry needs repair (browser_manager.py repair --apply)"})
        tabs = (mgr._load().get("tabs") or {})
        pending = [t for t in tabs.values() if t.get("submission_pending")]
        if pending:
            alerts.append({"kind": "unverified_submission_states", "severity": "high",
                           "detail": f"{len(pending)} tab(s) marked submission-pending"})
        now = time.time()
        expired = [t for t in tabs.values()
                   if t.get("state") not in {"CLOSED"} and t.get("owner")
                   and float(t.get("lease_expires_at") or 0) < now]
        if expired:
            alerts.append({"kind": "expired_worker_leases", "severity": "medium",
                           "detail": f"{len(expired)} tab lease(s) expired"})
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.orchestration.engine_hygiene import inspect_engines

        rep = inspect_engines(idle_timeout_min=10)
        if int(rep.get("orphan_count") or 0) > 0:
            alerts.append({"kind": "engine_orphans", "severity": "medium",
                           "detail": f"{rep.get('orphan_count')} orphan engine process(es)"})
    except Exception:  # noqa: BLE001
        pass
    for row in rows:
        tasks = int(row.get("tasksProcessed") or 0)
        failed = int(row.get("tasksFailed") or 0)
        if row["installed"] and row["enabled"] and tasks == 0 and row["kind"] in {"browser", "browser_cdp"}:
            alerts.append({"kind": "engine_installed_but_unused", "severity": "info",
                           "detail": f"{row['name']} installed/enabled but processed 0 tasks"})
        if tasks >= 3 and failed / max(1, tasks) > 0.5:
            alerts.append({"kind": "engine_repeatedly_failing", "severity": "high",
                           "detail": f"{row['name']} failed {failed}/{tasks} tasks"})
    from core.automation.browser_config import MODE_DESCRIPTIONS, MODES, family_dependency_report

    return {
        "mode": cfg.get("mode"),
        "modes": [{"mode": m, "description": MODE_DESCRIPTIONS[m]} for m in MODES],
        "allowGoogleChrome": bool(cfg.get("allow_google_chrome", True)),
        "allowChromiumFamily": bool(cfg.get("allow_chromium_family", True)),
        "preferences": cfg.get("preferences") or {},
        "families": family_dependency_report(cfg)["families_permitted"],
        "engines": [
            {
                "name": r["name"], "displayName": r["displayName"], "family": r["family"],
                "installed": r["installed"], "enabled": r["enabled"], "available": r["available"],
                "qualification": r["qualification"], "scope": r["scope"],
                "permittedByMode": r["permittedByMode"], "restriction": r["restriction"],
                "supportedOperations": r["supportedOperations"],
                "tasksProcessed": r["tasksProcessed"], "tasksSuccessful": r["tasksSuccessful"],
                "tasksFailed": r["tasksFailed"], "fallbackCount": r["fallbackCount"],
                "medianLatencyMs": r["medianLatencyMs"], "p95LatencyMs": r["p95LatencyMs"],
                "lastSuccess": r["lastSuccess"], "lastFailure": r["lastFailure"],
                "lastError": r["lastError"], "limitations": r["limitations"],
            }
            for r in rows
        ],
        "alerts": alerts,
        "previousSnapshots": len(cfg.get("previous") or []),
    }


def build_resource_history(root: str | Path | None = None, *, limit: int = 120) -> dict[str, Any]:
    """Measured engine/resource history (append-only JSONL written by governor samples)."""
    base = Path(root) if root else ROOT_DIR
    path = base / "logs" / "browser" / "resource_history.jsonl"
    if not path.is_file():
        return {"available": False, "rows": []}
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    except OSError:
        return {"available": False, "rows": []}
    return {"available": True, "rows": rows}


def build_independence_summary(root: str | Path | None = None) -> dict[str, Any]:
    try:
        from core.diagnostics.chrome_independence import build_independence

        rep = build_independence(root)
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}
    return {
        "mode": rep.get("mode"),
        "operations": [
            {"operation": o["operation"], "currentEngine": o["current_engine"],
             "chromeRequired": o["chrome_required"], "chromiumRequired": o["chromium_required"],
             "qualifiedAlternatives": o["qualified_alternatives"], "verified": o["verified"],
             "remainingBlocker": o["remaining_blocker"]}
            for o in rep.get("operations", [])
        ],
        "percentages": rep.get("percentages"),
        "workloads": rep.get("workloads"),
        "counts": rep.get("counts"),
    }


def build_browser_intelligence(
    root: str | Path | None = None,
    *,
    bench_path: str | Path | None = None,
    ledger_dir: str | Path | None = None,
) -> dict[str, Any]:
    root_path = Path(root) if root else ROOT_DIR
    return {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "timestamp": time.time(),
        "engines": build_engines(),
        "engineManagement": build_engine_management(root_path),
        "independence": build_independence_summary(root_path),
        "resourceHistory": build_resource_history(root_path),
        "governor": build_governor(root_path),
        "enginesRunning": build_engines_running(),
        "benchmark": build_benchmark(root_path, bench_path),
        "reviewQueue": build_review_queue(root_path, ledger_dir),
        "maintenance": build_maintenance(root_path),
    }
