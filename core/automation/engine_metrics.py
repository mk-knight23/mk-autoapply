"""Append-only engine execution metrics (real usage only, never simulated).

One JSON line per engine task:

    {"at": 1766..., "engine": "lightpanda", "operation": "discovery", "ok": true,
     "ms": 1215.0, "fallback": false, "error": "", "mode": "auto"}

Storage: ``<root>/logs/browser/engine_metrics.jsonl`` (override ``MK_ENGINE_METRICS``).
``summarize`` computes counts, success/failure, fallback count, median and p95 latency,
last success and last failure per engine — the dashboard and Chrome-independence report
read only from this file, so every number shown is a measured execution or explicit zero.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from statistics import median
from typing import Any


def metrics_path(root: str | Path | None = None) -> Path:
    override = os.environ.get("MK_ENGINE_METRICS", "").strip()
    if override:
        return Path(override).expanduser()
    base = Path(root or os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd())
    return base / "logs" / "browser" / "engine_metrics.jsonl"


def record_task(engine: str, operation: str, *, ok: bool, ms: float, fallback: bool = False,
                error: str = "", mode: str = "", root: str | Path | None = None) -> None:
    """Append one task metric; never raises (metrics must not break discovery)."""
    try:
        row = {
            "at": time.time(),
            "engine": str(engine or ""),
            "operation": str(operation or ""),
            "ok": bool(ok),
            "ms": round(float(ms or 0.0), 3),
            "fallback": bool(fallback),
            "error": str(error or "")[:200],
            "mode": str(mode or ""),
        }
        path = metrics_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    return float(ordered[idx])


def read_metrics(root: str | Path | None = None, *, limit: int = 5000) -> list[dict[str, Any]]:
    path = metrics_path(root)
    if not path.is_file():
        return []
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
        return []
    return rows


def summarize(root: str | Path | None = None, *, limit: int = 5000) -> dict[str, Any]:
    """Per-engine aggregate metrics measured from the append-only log."""
    rows = read_metrics(root, limit=limit)
    per: dict[str, dict[str, Any]] = {}
    for row in rows:
        engine = str(row.get("engine") or "unknown")
        entry = per.setdefault(engine, {
            "engine": engine, "tasks": 0, "successful": 0, "failed": 0, "fallbacks": 0,
            "latencies_ms": [], "last_success": "", "last_failure": "", "last_error": "",
            "operations": {},
        })
        entry["tasks"] += 1
        if row.get("fallback"):
            entry["fallbacks"] += 1
        op = str(row.get("operation") or "unknown")
        entry["operations"][op] = entry["operations"].get(op, 0) + 1
        entry["latencies_ms"].append(float(row.get("ms") or 0.0))
        at = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(float(row.get("at") or 0)))
        if row.get("ok"):
            entry["successful"] += 1
            entry["last_success"] = at
        else:
            entry["failed"] += 1
            entry["last_failure"] = at
            entry["last_error"] = str(row.get("error") or "")[:200]
    out: dict[str, Any] = {}
    for engine, entry in per.items():
        lat = entry.pop("latencies_ms")
        entry["median_latency_ms"] = round(float(median(lat)), 1) if lat else 0.0
        entry["p95_latency_ms"] = round(_p95(lat), 1)
        out[engine] = entry
    return {"total_records": len(rows), "engines": out}


def reset(root: str | Path | None = None) -> None:
    """Remove the metrics log (operator action only; used by tests/benchmarks)."""
    try:
        metrics_path(root).unlink(missing_ok=True)
    except OSError:
        pass
