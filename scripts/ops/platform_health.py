"""Read-only platform health report (driver presence, 7-day ledger, cooldowns, workers).

Usage:
    .venv/bin/python scripts/ops/platform_health.py [--root DIR] [--json] [--candidates]

``--root`` defaults to the current working directory and is treated as a runtime
root: ``applications.csv``, ``logs/platform_limits.json``, ``logs/orchestrator/state.json``
and ``core/platforms/`` are read from it when present, falling back to this repo's
``core/platforms`` for driver discovery.  Nothing is ever written.  Missing or corrupt
files degrade to ``unknown`` instead of raising.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.common import rate_limits  # noqa: E402

KNOWN_PLATFORMS: tuple[str, ...] = (
    "ziprecruiter",
    "mygreenhouse",
    "ats",
    "indeed",
    "simplyhired",
    "wellfound",
    "hiringcafe",
    "naukrigulf",
    "glassdoor",
    "dice",
    "builtin",
    "linkedin",
)

TRACKED_STATUSES: tuple[str, ...] = (
    "submitted",
    "failed",
    "skipped",
    "needs_review",
    "submission_unknown",
)

#: Names inside core/platforms/ that are shared infrastructure, not platform drivers.
_NON_DRIVER_ENTRIES = {"__pycache__", "base.py", "portal_handoff.py", "__init__.py", "aggregator"}

STATE_RELPATH = Path("logs") / "orchestrator" / "state.json"
LIMITS_RELPATH = Path("logs") / "platform_limits.json"
LEDGER_NAME = "applications.csv"
DEFAULT_WINDOW_DAYS = 7


# --------------------------------------------------------------------------- helpers

def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone().isoformat(timespec="seconds")
    except Exception:
        return None


def _fmt_seconds(sec: float) -> str:
    sec = max(0, int(sec))
    if sec >= 3600:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"
    if sec >= 60:
        return f"{sec // 60}m{sec % 60:02d}s"
    return f"{sec}s"


def _parse_ts(raw: str | None) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


# --------------------------------------------------------------------------- discovery

def discover_drivers(root: Path) -> tuple[list[str], Path | None]:
    """Scan core/platforms directory names for driver modules.

    Prefers ``<root>/core/platforms`` and falls back to this repo's copy.  Returns
    (driver dir names, directory used or None).
    """
    candidates = [root / "core" / "platforms", REPO_ROOT / "core" / "platforms"]
    for base in candidates:
        try:
            if not base.is_dir():
                continue
            names = sorted(
                entry.name
                for entry in base.iterdir()
                if entry.is_dir() and entry.name not in _NON_DRIVER_ENTRIES and not entry.name.startswith("_")
            )
            return names, base
        except OSError:
            continue
    return [], None


def match_driver_dirs(platform: str, drivers: Iterable[str]) -> list[str]:
    """Driver dirs belonging to ``platform`` (exact name, or ``<platform>_*`` family)."""
    name = platform.lower()
    return sorted(d for d in drivers if d == name or d.startswith(name + "_"))


# --------------------------------------------------------------------------- ledger

def load_ledger(
    csv_path: Path,
    *,
    now: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
) -> dict[str, Any]:
    """Stream applications.csv and count statuses per platform in the trailing window."""
    now = now or datetime.now()
    cutoff = now - timedelta(days=days)
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {s: 0 for s in TRACKED_STATUSES})
    window_rows: dict[str, int] = defaultdict(int)
    other_statuses: dict[str, int] = defaultdict(int)
    result: dict[str, Any] = {
        "available": False,
        "path": str(csv_path),
        "rows_scanned": 0,
        "rows_in_window": 0,
        "rows_unparseable_ts": 0,
        "window_days": days,
        "cutoff": cutoff.isoformat(timespec="seconds"),
        "platforms": {},
        "other_statuses": {},
        "error": None,
    }
    if not csv_path.is_file():
        result["error"] = "missing"
        return result
    try:
        with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or "platform" not in reader.fieldnames or "timestamp" not in reader.fieldnames:
                result["error"] = "missing required columns (timestamp, platform, status)"
                return result
            for row in reader:
                result["rows_scanned"] += 1
                platform = (row.get("platform") or "").strip().lower()
                status = (row.get("status") or "").strip().lower()
                ts = _parse_ts(row.get("timestamp"))
                if ts is None:
                    result["rows_unparseable_ts"] += 1
                    continue
                if ts < cutoff or ts > now + timedelta(days=1):
                    continue
                if not platform:
                    platform = "unknown"
                if status in TRACKED_STATUSES:
                    counts[platform][status] += 1
                else:
                    other_statuses[status or "unknown"] += 1
                window_rows[platform] += 1
                result["rows_in_window"] += 1
    except OSError as exc:
        result["error"] = f"unreadable: {exc}"
        return result
    result["available"] = True
    result["platforms"] = {name: dict(c) for name, c in sorted(counts.items())}
    result["window_rows"] = dict(sorted(window_rows.items()))
    result["other_statuses"] = dict(sorted(other_statuses.items()))
    return result


# --------------------------------------------------------------------------- cooldown

def cooldown_for(platform: str, limits_path: Path, *, now: float | None = None) -> tuple[dict[str, Any] | None, str]:
    """Active cooldown entry for ``platform`` plus a status label."""
    if not limits_path.is_file():
        return None, "no-limits-file"
    try:
        entry = rate_limits.active_cooldown(platform, path=limits_path, now=now)
    except Exception as exc:  # defensive: never fail the report
        return None, f"error: {exc}"
    if not entry:
        return None, "clear"
    return entry, "active"


# --------------------------------------------------------------------------- orchestrator state

def load_orchestrator_state(root: Path) -> dict[str, Any]:
    path = root / STATE_RELPATH
    out: dict[str, Any] = {"available": False, "path": str(path), "workers": {}, "error": None}
    if not path.is_file():
        out["error"] = "missing"
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            out["error"] = "invalid JSON object"
            return out
        workers = data.get("workers")
        out["workers"] = workers if isinstance(workers, dict) else {}
        out["available"] = True
        out["updated_at"] = _iso(data.get("updated_at"))
        out["mode"] = data.get("mode")
        out["candidate"] = data.get("candidate")
    except Exception as exc:
        out["error"] = f"unreadable: {exc}"
    return out


def workers_for_platform(platform: str, workers: dict[str, Any]) -> list[dict[str, Any]]:
    name = platform.lower()
    matched: list[dict[str, Any]] = []
    for wid, raw in sorted(workers.items()):
        w = raw if isinstance(raw, dict) else {}
        wplatform = str(w.get("platform") or "").strip().lower()
        if wplatform != name and not str(wid).lower().startswith(name + "-"):
            continue
        matched.append(
            {
                "id": str(w.get("id") or wid),
                "state": w.get("state") or "unknown",
                "attempts": w.get("attempts"),
                "pid": w.get("pid"),
                "exit_code": w.get("exit_code"),
                "started_at": _iso(w.get("started_at")),
                "finished_at": _iso(w.get("finished_at")),
            }
        )
    return matched


# --------------------------------------------------------------------------- candidates

def _registry_candidates_path(root: Path) -> Path | None:
    candidates: list[Path] = [root / "data" / "registry.sqlite"]
    env_dir = (os.environ.get("MK_DATA_DIR") or "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser() / "registry.sqlite")
    candidates.append(root.parent / "mk-autoapply-data" / "registry.sqlite")
    for p in candidates:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def list_candidates(root: Path) -> dict[str, Any]:
    """Read candidate rows from the registry SQLite file (read-only, no side effects)."""
    db = _registry_candidates_path(root)
    if db is None:
        return {"status": "registry unavailable", "path": None, "candidates": []}
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "candidates" not in tables:
                return {"status": "registry unavailable", "path": str(db), "candidates": []}
            rows = []
            for r in conn.execute(
                "SELECT candidate_id, full_name, status, live_apply_allowed, daily_limit, archived_at"
                " FROM candidates ORDER BY candidate_id"
            ):
                rows.append(
                    {
                        "candidate_id": r["candidate_id"],
                        "full_name": r["full_name"],
                        "status": r["status"],
                        "live_apply_allowed": bool(r["live_apply_allowed"]),
                        "daily_limit": r["daily_limit"],
                        "archived": bool(r["archived_at"]),
                    }
                )
            return {"status": "ok", "path": str(db), "candidates": rows}
        finally:
            conn.close()
    except Exception as exc:
        return {"status": f"registry unavailable ({exc})", "path": str(db), "candidates": []}


# --------------------------------------------------------------------------- report

def build_report(
    root: Path,
    *,
    platforms: Iterable[str] = KNOWN_PLATFORMS,
    now: datetime | None = None,
    now_ts: float | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    include_candidates: bool = False,
) -> dict[str, Any]:
    root = Path(root)
    now = now or datetime.now()
    drivers, driver_base = discover_drivers(root)
    ledger = load_ledger(root / LEDGER_NAME, now=now, days=days)
    limits_path = root / LIMITS_RELPATH
    state = load_orchestrator_state(root)

    platform_set = sorted(dict.fromkeys([*platforms]))
    rows: list[dict[str, Any]] = []
    mapped_dirs: set[str] = set()
    for name in platform_set:
        matched_dirs = match_driver_dirs(name, drivers)
        mapped_dirs.update(matched_dirs)
        counts = dict(ledger.get("platforms", {}).get(name) or {s: 0 for s in TRACKED_STATUSES})
        cooldown, cooldown_status = cooldown_for(name, limits_path, now=now_ts)
        workers = workers_for_platform(name, state.get("workers") or {})
        rows.append(
            {
                "platform": name,
                "driver_present": bool(matched_dirs),
                "driver_dirs": matched_dirs,
                "counts": counts,
                "rows_in_window": int(ledger.get("window_rows", {}).get(name, 0)),
                "cooldown": cooldown,
                "cooldown_status": cooldown_status,
                "workers": workers,
                "worker_count": len(workers),
            }
        )

    report: dict[str, Any] = {
        "root": str(root),
        "generated_at": now.isoformat(timespec="seconds"),
        "read_only": True,
        "window_days": days,
        "ledger": {
            "available": ledger["available"],
            "path": ledger["path"],
            "error": ledger.get("error"),
            "rows_scanned": ledger.get("rows_scanned", 0),
            "rows_in_window": ledger.get("rows_in_window", 0),
            "rows_unparseable_ts": ledger.get("rows_unparseable_ts", 0),
            "other_statuses": ledger.get("other_statuses", {}),
        },
        "limits": {"path": str(limits_path), "file_exists": limits_path.is_file()},
        "orchestrator_state": {
            "available": state["available"],
            "path": state["path"],
            "error": state.get("error"),
            "updated_at": state.get("updated_at"),
        },
        "driver_scan": {
            "directory": str(driver_base) if driver_base else None,
            "discovered": drivers,
            "unmapped": [d for d in drivers if d not in mapped_dirs],
        },
        "platforms": rows,
    }
    if include_candidates:
        report["candidates"] = list_candidates(root)
    return report


def render_table(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(
        f"Platform health — root={report['root']} window={report['window_days']}d "
        f"at={report['generated_at']} (read-only)"
    )
    ledger = report["ledger"]
    if ledger["available"]:
        lines.append(f"ledger: {ledger['rows_in_window']} rows in window / {ledger['rows_scanned']} scanned")
    else:
        lines.append(f"ledger: unknown ({ledger.get('error') or 'unavailable'})")
    if not report["limits"]["file_exists"]:
        lines.append("limits: no platform_limits.json (cooldowns unknown)")
    st = report["orchestrator_state"]
    lines.append(
        f"orchestrator state: {'ok' if st['available'] else 'unknown'} ({st.get('updated_at') or st.get('error')})"
    )
    lines.append("")

    header = (
        f"{'PLATFORM':<14} {'DRIVER':<9} {'SUBM':>6} {'FAIL':>6} {'SKIP':>7} {'REVW':>5} "
        f"{'UNKN':>5}  {'COOLDOWN':<26} WORKERS"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for row in report["platforms"]:
        c = row["counts"]
        if not ledger["available"]:
            counts_cell = f"{'?':>6} {'?':>6} {'?':>7} {'?':>5} {'?':>5}"
        else:
            counts_cell = (
                f"{c.get('submitted', 0):>6} {c.get('failed', 0):>6} {c.get('skipped', 0):>7} "
                f"{c.get('needs_review', 0):>5} {c.get('submission_unknown', 0):>5}"
            )
        cooldown = row["cooldown"]
        if cooldown:
            cd = f"{cooldown.get('kind')} {_fmt_seconds(cooldown.get('remaining', 0))}"
        elif row["cooldown_status"] == "no-limits-file":
            cd = "unknown"
        else:
            cd = "-"
        workers = ",".join(f"{w['id']}:{w['state']}" for w in row["workers"]) or "none"
        driver = "yes" if row["driver_present"] else "MISSING"
        lines.append(
            f"{row['platform']:<14} {driver:<9} {counts_cell}  {cd:<26} {workers}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only platform health report (never writes).")
    ap.add_argument("--root", default=".", help="Runtime root directory (default: cwd).")
    ap.add_argument("--json", action="store_true", help="Emit JSON instead of a table.")
    ap.add_argument("--candidates", action="store_true", help="Include candidate registry listing.")
    ap.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS, help="Ledger window in days (default 7).")
    args = ap.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    report = build_report(root, days=args.days, include_candidates=args.candidates)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_table(report))
        cand = report.get("candidates")
        if cand is not None:
            print("")
            if cand["candidates"]:
                print(f"candidates ({cand['status']}):")
                for c in cand["candidates"]:
                    flag = "live" if c["live_apply_allowed"] else "no-live"
                    print(
                        f"  {c['candidate_id']}  {c['full_name']}  status={c['status']}  "
                        f"{flag}  daily_limit={c['daily_limit']}  archived={c['archived']}"
                    )
            else:
                print(f"candidates: {cand['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
