"""Multi-candidate scheduler dry-run tick across canonical and legacy data roots.

Usage:
    .venv/bin/python scripts/ops/schedule_tick.py [--root DIR] [--json]
                                                  [--now ISO8601] [--limit N]
                                                  [--execute]

Default is DRY-RUN and strictly read-only:

* each data root from ``core.candidates.storage.candidate_data_roots(repo_root)`` is
  opened through an immutable / WAL-snapshot SQLite URI (``mode=ro``), so no
  ``CandidateRegistry`` is ever constructed against a live root and nothing is
  written there;
* every candidate that has a *schedule* row is reported with its schedule
  settings, submission counts taken from its own ``applications.csv`` using the
  same window logic as ``core.candidates.scheduler._count_window_submissions``,
  and an eligibility verdict produced by the real
  ``evaluate_schedule_eligibility``.  The ``CandidateContext`` passed to that
  check is built directly from the registry row (``CandidateContext.from_workspace``
  only derives paths — it never writes), so the verdict is genuine, not an
  approximation; if a candidate row is too broken to build a context, the row is
  reported with ``context_source: "unavailable"`` and no verdict;
* candidates are ordered fairly like the scheduler: least-recently-run first
  (``last_run_at`` ascending, ``NULL``/empty first), then ``candidate_id``.
* ``--limit N`` caps how many candidates are reported per root (and becomes
  ``limit_per_candidate`` with ``--execute``).

``--execute`` is explicitly opt-in and is the only mode that touches the
registries: for each root that already contains a ``registry.sqlite`` a
``CandidateRegistry`` is constructed and ``run_scheduler_tick`` is called with a
counting-only executor (``lambda ctx, sched: 0``).  That never launches a live
campaign, never starts a browser and never spawns external processes; the
scheduler only re-checks authorization/eligibility and stamps ``last_run_at``.
Roots without an existing registry are refused rather than initialised.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.candidates.allowlist import load_allowlist  # noqa: E402
from core.candidates.context import CandidateContext  # noqa: E402
from core.candidates.scheduler import (  # noqa: E402
    _count_window_submissions,
    evaluate_schedule_eligibility,
    run_scheduler_tick,
)
from core.candidates.storage import CandidateRegistry, candidate_data_roots  # noqa: E402

UNKNOWN = "unknown"

_CANDIDATE_COLUMNS = (
    "candidate_id",
    "full_name",
    "status",
    "authorization_status",
    "live_apply_allowed",
    "is_owner",
    "cdp_port",
    "daily_limit",
    "workspace_path",
)

_SCHEDULE_COLUMNS = (
    "candidate_id",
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
    """Open ``db_path`` for reading without creating sidecars in its directory.

    A WAL database opened with ``mode=ro`` still creates ``-shm``/``-wal`` files
    when the directory is writable, so when a non-empty ``-wal`` exists it is
    copied (db + wal) into a temp dir and read there; otherwise ``immutable=1``
    reads the main file with no locks at all.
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
            tmp_ctx = tempfile.TemporaryDirectory(prefix="sched_tick_")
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


def _int_or(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _schedule_dict(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "candidate_id": d.get("candidate_id"),
        "enabled": bool(d.get("enabled")),
        "mode": str(d.get("mode") or "dry_run").strip().lower(),
        "allowed_platforms": _json_list(d.get("allowed_platforms_json"), ["ats"]),
        "working_days": _json_list(
            d.get("working_days_json"), ["mon", "tue", "wed", "thu", "fri"]
        ),
        "start_hour": _int_or(d.get("start_hour"), 0),
        "end_hour": _int_or(d.get("end_hour"), 23),
        "timezone": str(d.get("timezone") or "UTC").strip(),
        "daily_limit": d.get("daily_limit"),
        "weekly_limit": d.get("weekly_limit"),
        "last_run_at": d.get("last_run_at"),
        "updated_at": d.get("updated_at", UNKNOWN),
    }


def _local_tz(tz_name: str) -> Any:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _read_schedules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    sched_cols = _table_columns(conn, "candidate_schedules")
    if sched_cols is None or "candidate_id" not in sched_cols:
        return []
    cols = [c for c in _SCHEDULE_COLUMNS if c in sched_cols]
    if not cols:
        return []
    try:
        rows = conn.execute(
            f"SELECT {', '.join(cols)} FROM candidate_schedules ORDER BY candidate_id"
        ).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for row in rows:
        d = dict(row)
        d.setdefault("candidate_id", None)
        if d.get("candidate_id"):
            out.append(d)
    return out


def _read_candidates(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    cand_cols = _table_columns(conn, "candidates")
    if cand_cols is None or "candidate_id" not in cand_cols:
        return {}
    cols = [c for c in _CANDIDATE_COLUMNS if c in cand_cols]
    if not cols:
        return {}
    try:
        rows = conn.execute(f"SELECT {', '.join(cols)} FROM candidates").fetchall()
    except sqlite3.Error:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        d = dict(row)
        cid = d.get("candidate_id")
        if cid:
            out[str(cid)] = d
    return out


def _workspace_for(root: Path, cid: str, row: dict[str, Any]) -> Path:
    raw = str(row.get("workspace_path") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return root / "candidates" / cid


def _build_context(root: Path, cid: str, row: dict[str, Any]) -> CandidateContext | None:
    """Build a real CandidateContext from a registry row without writing anything."""
    ws = _workspace_for(root, cid, row)
    try:
        return CandidateContext.from_workspace(
            cid,
            ws,
            is_owner=bool(row.get("is_owner")),
            display_name=str(row.get("full_name") or cid),
            authorization_status=str(row.get("authorization_status") or "pending"),
            live_apply_allowed=bool(row.get("live_apply_allowed")),
            cdp_port=_int_or(row.get("cdp_port"), 9222),
        )
    except (ValueError, OSError):
        return None


def _submission_counts(ctx: CandidateContext | None, tz_name: str, now_utc: datetime) -> dict[str, Any]:
    if ctx is None:
        return {"today": None, "week": None, "ledger": "no_context"}
    local_now = now_utc.astimezone(_local_tz(tz_name))
    try:
        today_cnt, week_cnt = _count_window_submissions(ctx.csv_path, local_now)
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        return {
            "today": None,
            "week": None,
            "ledger": "unreadable",
            "ledger_error": str(exc),
        }
    return {
        "today": today_cnt,
        "week": week_cnt,
        "ledger": "ok" if ctx.csv_path.is_file() else "absent",
    }


def _candidate_entry(
    root: Path,
    repo_root: Path,
    sched_raw: dict[str, Any],
    cand_row: dict[str, Any] | None,
    now_utc: datetime,
) -> dict[str, Any]:
    cid = str(sched_raw.get("candidate_id") or UNKNOWN)
    sched = _schedule_dict(sched_raw)
    entry: dict[str, Any] = {
        "root": str(root),
        "candidate_id": cid,
        "name": (cand_row or {}).get("full_name") or UNKNOWN,
        "status": (cand_row or {}).get("status") or UNKNOWN,
        "workspace_path": str(_workspace_for(root, cid, cand_row or {})),
        "schedule": sched,
        "context_source": "unavailable",
        "submissions": {"today": None, "week": None, "ledger": "no_context"},
        "eligibility": {"eligible": None, "reason": "no_candidate_context"},
    }

    if cand_row is None:
        entry["eligibility"] = {"eligible": None, "reason": "candidate_row_missing"}
        return entry

    ctx = _build_context(root, cid, cand_row)
    entry["submissions"] = _submission_counts(ctx, sched["timezone"], now_utc)
    if ctx is None:
        return entry
    entry["context_source"] = "readonly_from_registry_row"

    candidate_for_eval = {
        "candidate_id": cid,
        "full_name": cand_row.get("full_name"),
        "status": cand_row.get("status"),
        "daily_limit": cand_row.get("daily_limit"),
    }
    schedule_for_eval = {
        "enabled": sched["enabled"],
        "mode": sched["mode"],
        "timezone": sched["timezone"],
        "working_days": sched["working_days"],
        "start_hour": sched["start_hour"],
        "end_hour": sched["end_hour"],
        "daily_limit": sched["daily_limit"],
        "weekly_limit": sched["weekly_limit"],
    }
    try:
        eligible, reason = evaluate_schedule_eligibility(
            candidate_for_eval,
            schedule_for_eval,
            ctx,
            repo_root=repo_root,
            now_utc=now_utc,
            allowlist=load_allowlist(root),
        )
    except Exception as exc:  # defensive: never let one bad row abort the tick
        eligible, reason = None, f"eligibility_error:{type(exc).__name__}"
    entry["eligibility"] = {"eligible": eligible, "reason": reason}
    return entry


def read_root(root: Path, repo_root: Path, now_utc: datetime, limit: int | None) -> dict[str, Any]:
    """Read one data root read-only and report every candidate that has a schedule."""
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
            candidates = _read_candidates(conn)
            schedules = _read_schedules(conn)
        # Fair ordering, identical to scheduler._run_scheduler_tick_unlocked.
        schedules.sort(key=lambda s: str(s.get("last_run_at") or ""))
        entries = [
            _candidate_entry(root, repo_root, s, candidates.get(str(s.get("candidate_id") or "")), now_utc)
            for s in schedules
        ]
        if limit is not None and limit >= 0:
            entries = entries[:limit]
        entry["candidates"] = entries
    except Exception as exc:  # corrupt/unreadable registries degrade, never raise
        entry["status"] = "unavailable"
        entry["error"] = str(exc)
        entry["candidates"] = []
    return entry


def build_dry_run(root: Path | str, *, now_utc: datetime | None = None, limit: int | None = None) -> dict[str, Any]:
    root_path = Path(root).expanduser().resolve()
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        roots = candidate_data_roots(root_path)
    except Exception:
        roots = [root_path.parent / "mk-autoapply-data"]
    payload: dict[str, Any] = {
        "mode": "dry_run",
        "read_only": True,
        "repo_root": str(root_path),
        "now_utc": now.isoformat(),
        "limit": limit,
        "notes": [
            "dry-run: registries opened read-only (immutable / WAL snapshot), nothing written",
            "CandidateContext built from registry row via CandidateContext.from_workspace (no writes)",
            "eligibility from core.candidates.scheduler.evaluate_schedule_eligibility",
            "--execute is opt-in and required to build CandidateRegistry and call run_scheduler_tick",
        ],
        "roots": [read_root(r, root_path, now, limit) for r in roots],
    }
    return payload


def execute_roots(root: Path | str, *, now_utc: datetime | None = None, limit: int | None = None) -> dict[str, Any]:
    """--execute: build each existing registry and run one scheduler tick (counting executor)."""
    root_path = Path(root).expanduser().resolve()
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        roots = candidate_data_roots(root_path)
    except Exception:
        roots = [root_path.parent / "mk-autoapply-data"]
    limit_per_candidate = 5 if limit is None else max(1, int(limit))
    out_roots: list[dict[str, Any]] = []
    for r in roots:
        db_path = Path(r) / "registry.sqlite"
        if not db_path.is_file():
            out_roots.append(
                {
                    "root": str(r),
                    "registry": str(db_path),
                    "status": "refused",
                    "error": "registry.sqlite not found; refusing to initialise a new registry",
                    "results": [],
                }
            )
            continue
        try:
            registry = CandidateRegistry(data_dir=r, repo_root=root_path)
            results = run_scheduler_tick(
                registry,
                now_utc=now,
                limit_per_candidate=limit_per_candidate,
                executor=lambda ctx, sched: 0,
            )
        except Exception as exc:
            out_roots.append(
                {"root": str(r), "registry": str(db_path), "status": "unavailable", "error": str(exc), "results": []}
            )
            continue
        out_roots.append(
            {"root": str(r), "registry": str(db_path), "status": "ok", "error": None, "results": results}
        )
    return {
        "mode": "execute",
        "read_only": False,
        "repo_root": str(root_path),
        "now_utc": now.isoformat(),
        "limit_per_candidate": limit_per_candidate,
        "executor": "counting_only (lambda ctx, sched: 0)",
        "notes": [
            "--execute: built CandidateRegistry per root and called run_scheduler_tick",
            "executor only counts: no live campaign launch, no browser, no external processes",
        ],
        "roots": out_roots,
    }


def render_table(payload: dict[str, Any]) -> str:
    lines: list[str] = [
        f"Scheduler tick ({payload['mode']}) now={payload['now_utc']} repo_root={payload['repo_root']}"
    ]
    roots = payload.get("roots", [])
    if not roots:
        lines.append("no candidate data roots found")
        return "\n".join(lines)
    for entry in roots:
        lines.append("")
        header = f"root: {entry['root']}  [{entry['status']}]"
        if entry.get("error"):
            header += f"  error={entry['error']}"
        lines.append(header)
        if payload["mode"] == "execute":
            results = entry.get("results", [])
            if not results:
                lines.append("  (no candidates processed)")
            for res in results:
                lines.append(f"  {json.dumps(res, sort_keys=True)}")
            continue
        cands = entry.get("candidates", [])
        if not cands:
            lines.append("  (no scheduled candidates)")
            continue
        for c in cands:
            sched = c["schedule"]
            subs = c["submissions"]
            elig = c["eligibility"]
            lines.append(
                f"  {c['candidate_id']}  {c['name']}  status={c['status']} "
                f"enabled={sched['enabled']} mode={sched['mode']} "
                f"daily={sched['daily_limit']} weekly={sched['weekly_limit']} "
                f"tz={sched['timezone']}"
            )
            lines.append(
                f"    submissions today={subs.get('today')} week={subs.get('week')} "
                f"ledger={subs.get('ledger')} last_run_at={sched['last_run_at']} "
                f"context={c['context_source']}"
            )
            lines.append(
                f"    eligibility={elig.get('eligible')} reason={elig.get('reason')}"
            )
    return "\n".join(lines)


def _parse_now(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid --now timestamp {raw!r}: {exc}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Multi-candidate scheduler tick. Default is a read-only DRY-RUN: registries are "
            "opened immutable/read-only, nothing is written, and no process is spawned. "
            "--execute is opt-in: it builds CandidateRegistry for existing registries only and "
            "calls run_scheduler_tick with a counting-only executor (lambda ctx, sched: 0) — "
            "no live campaign launch, no browser, no external processes."
        )
    )
    ap.add_argument("--root", default=".", help="Repo root directory (default: cwd).")
    ap.add_argument("--json", action="store_true", help="Emit JSON instead of a table.")
    ap.add_argument("--now", default=None, help="Evaluation timestamp, ISO8601 (default: now UTC).")
    ap.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max candidates reported per root in dry-run; limit_per_candidate with --execute.",
    )
    ap.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Opt-in: build CandidateRegistry and run one scheduler tick with a counting-only "
            "executor. Required to touch registries; dry-run writes nothing."
        ),
    )
    args = ap.parse_args(argv)
    try:
        now_utc = _parse_now(args.now)
    except argparse.ArgumentTypeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.execute:
        payload = execute_roots(args.root, now_utc=now_utc, limit=args.limit)
    else:
        payload = build_dry_run(args.root, now_utc=now_utc, limit=args.limit)

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    else:
        print(render_table(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
