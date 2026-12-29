"""Safe candidate data-root consolidation tool.

Plans / applies / verifies / rolls back copying one candidate workspace + its registry
row/events/schedule from a stray data root (for example ``~/.mk-autoapply-data``) into
the canonical root (default ``~/mk-autoapply-data``).

Safety properties:
- Dry-run by default (``plan`` reports only); ``--apply`` required to mutate.
- Original source workspace & registry are never deleted or modified.
- Target registry is backed up with SQLite's online backup API before any write.
- Refuses to copy while a Chrome process is running on the source browser profile.
- Idempotent: re-running apply against the same successfully migrated candidate is a no-op.
- Writes a manifest; ``--rollback`` removes only the newly created target copy + target
  registry rows (source untouched), after backing up the target registry.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

_TEXT_EXTENSIONS = {".json", ".yaml", ".yml", ".md", ".txt", ".py", ".env", ".example"}
_SKIP_REWRITE_PARTS = {"browser_data", "logs/evidence", "node_modules", ".venv"}
_MAX_REWRITE_BYTES = 5 * 1024 * 1024


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sqlite_backup(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(src)) as s_conn, sqlite3.connect(str(dst)) as d_conn:
        s_conn.backup(d_conn)


def _copy_schema(src: Path, dst: Path) -> None:
    with sqlite3.connect(str(src)) as s_conn:
        rows = s_conn.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall()
    with sqlite3.connect(str(dst)) as d_conn:
        for _typ, _name, sql in rows:
            try:
                d_conn.execute(sql)
            except sqlite3.OperationalError:
                pass
        d_conn.commit()


def _chrome_running_for_profile(source_ws: Path, ps_output: str | None = None) -> list[int]:
    if ps_output is None:
        try:
            ps_output = subprocess.check_output(["ps", "-axo", "pid=,command="], text=True, timeout=5.0)
        except (OSError, subprocess.SubprocessError):
            ps_output = ""
    needles = (str(source_ws / "browser_data"), str(source_ws / "user_data"))
    found: list[int] = []
    for line in (ps_output or "").splitlines():
        if "Google Chrome" not in line and "chrome" not in line.lower():
            continue
        if any(n in line for n in needles):
            parts = line.strip().split(None, 1)
            if parts and parts[0].isdigit():
                found.append(int(parts[0]))
    return found


def _rewrite_paths(target_ws: Path, old_prefixes: list[str], new_prefix: str) -> int:
    changed = 0
    for cur, subdirs, files in os.walk(target_ws):
        cur_path = Path(cur)
        rel = cur_path.relative_to(target_ws).as_posix()
        if any(part in rel for part in ("browser_data", "node_modules", ".venv")):
            subdirs[:] = []
            continue
        for fn in files:
            p = cur_path / fn
            if p.suffix.lower() not in _TEXT_EXTENSIONS or p.is_symlink():
                continue
            try:
                if p.stat().st_size > _MAX_REWRITE_BYTES:
                    continue
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            new = text
            for old in old_prefixes:
                if old and old in new:
                    new = new.replace(old, new_prefix)
            if new != text:
                p.write_text(new, encoding="utf-8")
                changed += 1
    return changed


def plan_migration(
    source_root: Path,
    target_root: Path,
    candidate_id: str,
    *,
    ps_output: str | None = None,
) -> dict[str, Any]:
    source_root = Path(source_root).expanduser().resolve()
    target_root = Path(target_root).expanduser().resolve()
    src_ws = source_root / "candidates" / candidate_id
    dst_ws = target_root / "candidates" / candidate_id
    src_db = source_root / "registry.sqlite"
    dst_db = target_root / "registry.sqlite"
    result: dict[str, Any] = {
        "candidate_id": candidate_id,
        "source_root": str(source_root),
        "target_root": str(target_root),
        "source_workspace": str(src_ws),
        "target_workspace": str(dst_ws),
        "source_exists": src_ws.is_dir(),
        "target_exists": dst_ws.exists(),
        "source_registry": str(src_db),
        "target_registry": str(dst_db),
        "blockers": [],
        "actions": [],
    }
    if not src_ws.is_dir():
        result["blockers"].append("source_workspace_missing")
    if src_ws.exists() and dst_ws.exists():
        # Idempotent when target exists and points at target workspace.
        try:
            with sqlite3.connect(str(dst_db)) as conn:
                row = conn.execute("SELECT workspace_path FROM candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
            if row and Path(row[0]).resolve() == dst_ws:
                result["already_migrated"] = True
            else:
                result["blockers"].append("target_workspace_already_exists")
        except sqlite3.Error:
            result["blockers"].append("target_registry_unreadable")
    if src_ws.is_dir() and dst_ws.exists() and not result.get("already_migrated"):
        result["blockers"].append("target_workspace_already_exists")
    if not result.get("already_migrated"):
        running = _chrome_running_for_profile(src_ws, ps_output=ps_output)
        if running:
            result["blockers"].append(f"chrome_running_on_source_profile:{running[:3]}")
    if src_db.is_file() and not result.get("already_migrated"):
        try:
            with sqlite3.connect(str(src_db)) as conn:
                row = conn.execute("SELECT candidate_id, full_name, status FROM candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
            if not row:
                result["blockers"].append("candidate_not_in_source_registry")
            else:
                result["source_candidate"] = {"candidate_id": row[0], "full_name": row[1], "status": row[2]}
        except sqlite3.Error as exc:
            result["blockers"].append(f"source_registry_error:{exc}")
    elif not src_db.is_file():
        result["blockers"].append("source_registry_missing")

    result["actions"] = [
        "backup target registry with sqlite backup API",
        "copy candidate workspace to target (source preserved)",
        "rewrite absolute source paths inside copied JSON/YAML/MD/TXT files",
        "merge candidate row, events and schedule into target registry",
        "write manifest for verify/rollback",
    ]
    result["ok"] = not result["blockers"]
    return result


def apply_migration(
    source_root: Path,
    target_root: Path,
    candidate_id: str,
    *,
    manifest_dir: Path | None = None,
    ps_output: str | None = None,
) -> dict[str, Any]:
    raw_root = Path(source_root).expanduser().absolute()
    plan = plan_migration(source_root, target_root, candidate_id, ps_output=ps_output)
    if plan.get("already_migrated"):
        plan["applied"] = False
        plan["message"] = "already migrated"
        return plan
    if not plan["ok"]:
        plan["applied"] = False
        return plan

    source_root = Path(plan["source_root"])
    target_root = Path(plan["target_root"])
    src_ws = Path(plan["source_workspace"])
    dst_ws = Path(plan["target_workspace"])
    src_db = Path(plan["source_registry"])
    dst_db = Path(plan["target_registry"])
    ts = time.strftime("%Y%m%d-%H%M%S")
    bdir = Path(manifest_dir) if manifest_dir else target_root / "system" / "migrations" / ts
    bdir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "candidate_id": candidate_id,
        "source_root": str(source_root),
        "target_root": str(target_root),
        "source_workspace": str(src_ws),
        "target_workspace": str(dst_ws),
        "source_registry_sha256": _sha256(src_db),
    }
    target_db_backup = bdir / "target_registry_before.sqlite"
    if dst_db.is_file():
        _sqlite_backup(dst_db, target_db_backup)
        manifest["target_registry_backup"] = str(target_db_backup)
    else:
        target_root.mkdir(parents=True, exist_ok=True)

    # copy workspace (source stays untouched)
    dst_ws.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_ws, dst_ws, symlinks=True, ignore=shutil.ignore_patterns(".portal-locks", "*.lock", "Singleton*"))
    manifest["copied"] = True

    # rewrite absolute paths inside the copy (include /var vs /private/var symlink variants)
    raw_ws = raw_root / "candidates" / candidate_id

    def _variants(values: tuple[Path, ...]) -> list[str]:
        found: set[str] = set()
        for value in values:
            raw = str(value)
            found.add(raw)
            if raw.startswith(("/private/var/", "/private/tmp/")):
                found.add(raw.removeprefix("/private"))
            if raw.startswith(("/var/", "/tmp/")):
                found.add("/private" + raw)
        return sorted((v for v in found if v), key=len, reverse=True)

    # Workspace paths must be rewritten to the target WORKSPACE (not merely target root),
    # then broader root paths to the target root.
    replacements = _rewrite_paths(dst_ws, _variants((src_ws, raw_ws)), str(dst_ws))
    replacements += _rewrite_paths(dst_ws, _variants((source_root, raw_root)), str(target_root))
    manifest["path_rewrites"] = replacements

    # ensure target registry schema + merge candidate/events/schedule
    if not dst_db.is_file():
        _copy_schema(src_db, dst_db)
    else:
        # Ensure required tables exist in an existing/synthetic target registry.
        _copy_schema(src_db, dst_db)
    with sqlite3.connect(str(src_db)) as s_conn, sqlite3.connect(str(dst_db)) as d_conn:
        s_conn.row_factory = sqlite3.Row
        d_conn.row_factory = sqlite3.Row
        row = s_conn.execute("SELECT * FROM candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
        data = dict(row)
        data["workspace_path"] = str(dst_ws)
        cols = list(data.keys())
        placeholders = ",".join("?" for _ in cols)
        d_conn.execute(
            f"INSERT OR REPLACE INTO candidates ({','.join(cols)}) VALUES ({placeholders})",
            [data[c] for c in cols],
        )
        # events + schedule only when absent for this candidate (idempotent retry safety)
        n_events = d_conn.execute("SELECT COUNT(*) FROM candidate_events WHERE candidate_id=?", (candidate_id,)).fetchone()[0]
        if n_events == 0:
            ev_cols = [r[1] for r in s_conn.execute("PRAGMA table_info(candidate_events)").fetchall()]
            for ev in s_conn.execute("SELECT * FROM candidate_events WHERE candidate_id=?", (candidate_id,)).fetchall():
                d_ev = dict(ev)
                d_ev.pop("id", None)
                use_cols = [c for c in ev_cols if c in d_ev]
                d_conn.execute(
                    f"INSERT INTO candidate_events ({','.join(use_cols)}) VALUES ({','.join('?' for _ in use_cols)})",
                    [d_ev[c] for c in use_cols],
                )
        sch = s_conn.execute("SELECT * FROM candidate_schedules WHERE candidate_id=?", (candidate_id,)).fetchone()
        if sch:
            d_sch = dict(sch)
            sch_cols = list(d_sch.keys())
            d_conn.execute(
                f"INSERT OR REPLACE INTO candidate_schedules ({','.join(sch_cols)}) VALUES ({','.join('?' for _ in sch_cols)})",
                [d_sch[c] for c in sch_cols],
            )
        d_conn.commit()

    manifest_path = bdir / "manifest.json"
    manifest["manifest_path"] = str(manifest_path)
    manifest["status"] = "applied"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    plan.update({"applied": True, "manifest": manifest})
    return plan


def verify_migration(manifest_path: Path) -> dict[str, Any]:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    candidate_id = manifest["candidate_id"]
    dst_ws = Path(manifest["target_workspace"])
    dst_db = Path(manifest["target_root"]) / "registry.sqlite"
    checks: dict[str, Any] = {"candidate_id": candidate_id, "target_workspace_exists": dst_ws.is_dir()}
    try:
        with sqlite3.connect(str(dst_db)) as conn:
            row = conn.execute("SELECT workspace_path, status FROM candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
        checks["target_registry_row"] = bool(row)
        checks["workspace_path_matches"] = bool(row and Path(row[0]).resolve() == dst_ws.resolve())
        checks["status"] = row[1] if row else None
    except sqlite3.Error as exc:
        checks["registry_error"] = str(exc)
    stale_hits = 0
    prof = dst_ws / "profile.json"
    if prof.is_file():
        try:
            txt = prof.read_text(encoding="utf-8")
            stale_hits += txt.count(manifest["source_root"])
        except OSError:
            pass
    checks["source_root_mentions_in_profile"] = stale_hits
    checks["ok"] = bool(
        checks["target_workspace_exists"]
        and checks.get("target_registry_row")
        and checks.get("workspace_path_matches")
        and stale_hits == 0
    )
    return checks


def rollback_migration(manifest_path: Path) -> dict[str, Any]:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    candidate_id = manifest["candidate_id"]
    dst_ws = Path(manifest["target_workspace"]).resolve()
    expected_parent = (Path(manifest["target_root"]) / "candidates").resolve()
    if dst_ws.parent != expected_parent:
        return {"ok": False, "error": "target workspace outside expected candidates dir"}
    removed = False
    if dst_ws.is_dir():
        shutil.rmtree(dst_ws)
        removed = True
    db_backup = None
    dst_db = Path(manifest["target_root"]) / "registry.sqlite"
    if dst_db.is_file():
        db_backup = dst_db.with_name(f"registry.sqlite.bak-rollback-{time.strftime('%Y%m%d-%H%M%S')}")
        _sqlite_backup(dst_db, db_backup)
        with sqlite3.connect(str(dst_db)) as conn:
            conn.execute("DELETE FROM candidate_events WHERE candidate_id=?", (candidate_id,))
            conn.execute("DELETE FROM candidate_schedules WHERE candidate_id=?", (candidate_id,))
            conn.execute("DELETE FROM candidates WHERE candidate_id=?", (candidate_id,))
            conn.commit()
    manifest["status"] = "rolled_back"
    manifest["rolled_back_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    Path(manifest_path).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"ok": True, "removed_target_workspace": removed, "target_registry_backup": str(db_backup), "manifest": str(manifest_path)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Consolidate a candidate workspace into the canonical data root (dry-run default).")
    ap.add_argument("--source-root", default=str(Path.home() / ".mk-autoapply-data"))
    ap.add_argument("--target-root", default=str(Path.home() / "mk-autoapply-data"))
    ap.add_argument("--candidate", required=False, help="Candidate ID, e.g. MK-0002")
    ap.add_argument("--apply", action="store_true", help="Apply migration (without it, print the plan only).")
    ap.add_argument("--verify", metavar="MANIFEST", help="Verify a migration manifest.")
    ap.add_argument("--rollback", metavar="MANIFEST", help="Roll back a migration manifest.")
    args = ap.parse_args(argv)
    if args.verify:
        out = verify_migration(Path(args.verify))
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0 if out.get("ok") else 1
    if args.rollback:
        out = rollback_migration(Path(args.rollback))
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0 if out.get("ok") else 1
    if not args.candidate:
        ap.error("--candidate is required for plan/apply")
    if args.apply:
        out = apply_migration(Path(args.source_root), Path(args.target_root), args.candidate)
    else:
        out = plan_migration(Path(args.source_root), Path(args.target_root), args.candidate)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0 if out.get("ok") or out.get("applied") or out.get("already_migrated") else 1


if __name__ == "__main__":
    raise SystemExit(main())
