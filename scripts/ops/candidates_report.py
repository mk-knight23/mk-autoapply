"""Read-only multi-candidate report across canonical and legacy data roots.

Usage:
    .venv/bin/python scripts/ops/candidates_report.py [--root DIR] [--json]

``--root`` defaults to the current working directory and is passed to
``core.candidates.storage.candidate_data_roots`` so the canonical data root
(``$MK_DATA_DIR`` or ``<repo parent>/mk-autoapply-data``) is read first and the
legacy ``~/.mk-autoapply-data`` root second when it exists.  Every registry is
opened with SQLite URI ``mode=ro``; nothing is ever written and no
``CandidateRegistry`` is instantiated against a live root.  Missing or corrupt
registries degrade to a status/error string instead of raising.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.candidates.storage import candidate_data_roots  # noqa: E402

UNKNOWN = "unknown"

_REPORT_COLUMNS = (
    "candidate_id",
    "full_name",
    "email",
    "status",
    "authorization_status",
    "live_apply_allowed",
    "is_owner",
    "cdp_port",
    "target_roles_json",
    "daily_limit",
    "workspace_path",
    "created_at",
    "updated_at",
    "archived_at",
)

_SCHEDULE_COLUMNS = (
    "enabled",
    "allowed_platforms_json",
    "working_days_json",
    "start_hour",
    "end_hour",
    "timezone",
    "daily_limit",
    "weekly_limit",
    "mode",
    "last_run_at",
    "updated_at",
)


@contextlib.contextmanager
def _open_readonly(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open ``db_path`` for reading without touching the source directory.

    ``mode=ro`` on a WAL database still creates ``-shm``/``-wal`` sidecars when the
    directory is writable, so we never open the live file directly: when a
    non-empty ``-wal`` exists we snapshot db+wal into a temp dir and read there;
    otherwise ``immutable=1`` reads the main file with no sidecars or locks.
    """
    wal_path = db_path.with_name(db_path.name + "-wal")
    tmp_ctx: tempfile.TemporaryDirectory | None = None
    try:
        has_wal = False
        try:
            has_wal = wal_path.is_file() and wal_path.stat().st_size > 0
        except OSError:
            has_wal = False
        if has_wal:
            tmp_ctx = tempfile.TemporaryDirectory(prefix="cand_report_")
            snap = Path(tmp_ctx.name) / db_path.name
            shutil.copy2(db_path, snap)
            shutil.copy2(wal_path, snap.with_name(snap.name + "-wal"))
            conn = sqlite3.connect(f"file:{quote(str(snap))}?mode=ro", uri=True, timeout=5.0)
        else:
            conn = sqlite3.connect(
                f"file:{quote(str(db_path))}?mode=ro&immutable=1", uri=True, timeout=5.0
            )
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str] | None:
    """Columns of ``table`` or None when the table does not exist."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not row:
        return None
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _json_list(raw: Any, default: list[str]) -> list[str]:
    try:
        parsed = json.loads(raw) if raw not in (None, "") else default
    except (ValueError, TypeError):
        return list(default)
    if isinstance(parsed, list):
        return [str(x) for x in parsed]
    return list(default)


def _schedule_for(conn: sqlite3.Connection, candidate_id: str, schedule_cols: set[str] | None) -> Any:
    if schedule_cols is None:
        return UNKNOWN
    if "candidate_id" not in schedule_cols:
        return UNKNOWN
    cols = [c for c in _SCHEDULE_COLUMNS if c in schedule_cols]
    if not cols:
        return UNKNOWN
    try:
        row = conn.execute(
            f"SELECT {', '.join(cols)} FROM candidate_schedules WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    except sqlite3.Error:
        return UNKNOWN
    if not row:
        return None
    d = dict(row)
    out: dict[str, Any] = {
        "enabled": bool(d.get("enabled")) if "enabled" in d else UNKNOWN,
        "allowed_platforms": _json_list(d.get("allowed_platforms_json"), ["ats"])
        if "allowed_platforms_json" in d
        else UNKNOWN,
        "working_days": _json_list(d.get("working_days_json"), ["mon", "tue", "wed", "thu", "fri"])
        if "working_days_json" in d
        else UNKNOWN,
        "daily_limit": d.get("daily_limit", UNKNOWN),
        "weekly_limit": d.get("weekly_limit", UNKNOWN),
        "mode": d.get("mode", UNKNOWN),
        "timezone": d.get("timezone", UNKNOWN),
        "start_hour": d.get("start_hour", UNKNOWN),
        "end_hour": d.get("end_hour", UNKNOWN),
        "last_run_at": d.get("last_run_at"),
        "updated_at": d.get("updated_at", UNKNOWN),
    }
    return out


def _last_event_for(conn: sqlite3.Connection, candidate_id: str, event_cols: set[str] | None) -> Any:
    if event_cols is None or "candidate_id" not in event_cols or "created_at" not in event_cols:
        return UNKNOWN
    try:
        row = conn.execute(
            "SELECT MAX(created_at) AS last_event_at FROM candidate_events WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    except sqlite3.Error:
        return UNKNOWN
    return row["last_event_at"] if row and row["last_event_at"] else None


def read_root(root: Path) -> dict[str, Any]:
    """Read one data root's registry (read-only) and return its candidate listing."""
    root = Path(root)
    db_path = root / "registry.sqlite"
    entry: dict[str, Any] = {
        "root": str(root),
        "registry": str(db_path),
        "status": "ok",
        "error": None,
        "candidates": [],
    }
    try:
        if not db_path.is_file():
            entry["status"] = "missing"
            entry["error"] = "registry.sqlite not found"
            return entry
    except OSError as exc:
        entry["status"] = "unreadable"
        entry["error"] = str(exc)
        return entry

    try:
        with _open_readonly(db_path) as conn:
            cand_cols = _table_columns(conn, "candidates")
            if cand_cols is None:
                entry["status"] = "no candidates table"
                return entry
            sched_cols = _table_columns(conn, "candidate_schedules")
            event_cols = _table_columns(conn, "candidate_events")
            cols = [c for c in _REPORT_COLUMNS if c in cand_cols]
            order_col = "candidate_id" if "candidate_id" in cand_cols else "rowid"
            rows = conn.execute(
                f"SELECT {', '.join(cols)} FROM candidates ORDER BY {order_col}"
            ).fetchall()
            for row in rows:
                d = dict(row)
                cid = d.get("candidate_id", UNKNOWN)
                status = d.get("status", UNKNOWN)
                paused: Any = (
                    status in ("paused", "archived", "stopped") if isinstance(status, str) else UNKNOWN
                )
                entry["candidates"].append(
                    {
                        "root": str(root),
                        "candidate_id": cid,
                        "full_name": d.get("full_name", UNKNOWN),
                        "email": d.get("email", UNKNOWN),
                        "status": status,
                        "paused": paused,
                        "is_owner": bool(d.get("is_owner")) if "is_owner" in d else UNKNOWN,
                        "authorization_status": d.get("authorization_status", UNKNOWN),
                        "live_apply_allowed": bool(d.get("live_apply_allowed"))
                        if "live_apply_allowed" in d
                        else UNKNOWN,
                        "cdp_port": d.get("cdp_port", UNKNOWN),
                        "daily_limit": d.get("daily_limit", UNKNOWN),
                        "target_roles": _json_list(d.get("target_roles_json"), [])
                        if "target_roles_json" in d
                        else UNKNOWN,
                        "workspace_path": d.get("workspace_path", UNKNOWN),
                        "created_at": d.get("created_at", UNKNOWN),
                        "updated_at": d.get("updated_at", UNKNOWN),
                        "archived_at": d.get("archived_at"),
                        "schedule": _schedule_for(conn, cid, sched_cols),
                        "last_event_at": _last_event_for(conn, cid, event_cols),
                    }
                )
    except Exception as exc:  # defensive: corrupt/unreadable registries never raise
        entry["status"] = "unavailable"
        entry["error"] = str(exc)
        entry["candidates"] = []
    return entry


def build_report(root: Path | str = ".") -> list[dict[str, Any]]:
    root_path = Path(root).expanduser().resolve()
    try:
        roots = candidate_data_roots(root_path)
    except Exception:
        roots = [root_path.parent / "mk-autoapply-data"]
    return [read_root(r) for r in roots]


def render_table(report: list[dict[str, Any]]) -> str:
    lines: list[str] = ["Candidates report (read-only)"]
    if not report:
        lines.append("no candidate data roots found")
        return "\n".join(lines)
    for entry in report:
        lines.append("")
        header = f"root: {entry['root']}  [{entry['status']}]"
        if entry.get("error"):
            header += f"  error={entry['error']}"
        lines.append(header)
        if not entry["candidates"]:
            lines.append("  (no candidates)")
            continue
        for c in entry["candidates"]:
            who = c["full_name"]
            if c.get("email") and c["email"] != UNKNOWN:
                who += f" <{c['email']}>"
            sched = c["schedule"]
            if sched == UNKNOWN:
                sched_txt = "schedule=unknown"
            elif sched is None:
                sched_txt = "schedule=none"
            else:
                sched_txt = (
                    f"schedule enabled={sched['enabled']} mode={sched['mode']} "
                    f"daily={sched['daily_limit']} weekly={sched['weekly_limit']} "
                    f"tz={sched['timezone']}"
                )
            last_ev = c["last_event_at"] if c["last_event_at"] is not None else UNKNOWN
            lines.append(
                f"  {c['candidate_id']}  {who}  status={c['status']} paused={c['paused']} "
                f"owner={c['is_owner']} live={c['live_apply_allowed']} cdp_port={c['cdp_port']} "
                f"daily_limit={c['daily_limit']} {sched_txt} last_event={last_ev}"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only multi-candidate report (never writes).")
    ap.add_argument("--root", default=".", help="Repo root directory (default: cwd).")
    ap.add_argument("--json", action="store_true", help="Emit JSON instead of a table.")
    args = ap.parse_args(argv)

    report = build_report(args.root)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
