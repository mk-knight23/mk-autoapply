"""Workspace & runtime hygiene utility — clean caches, expired claims, old run logs, and oversized debug dumps.

Dry-run by default; pass ``--apply`` to delete/trim files. Never removes candidate data
(``profile.json``, ``answers.json``, ``applications.csv``, ``config.yaml``, ``queue_state.json``,
``resumes/``, ``user_data/``, ``queue/``, ``logs/evidence/``, ``logs/unknown_questions.json``,
``STOP``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.company_guard import CLAIM_TTL_SECONDS  # noqa: E402

_SKIP_TREE_PARTS = {".venv", "node_modules", ".git", "user_data"}
_STALE_PROBE_GLOBS = (
    "zr_probe_*.log",
    "destination_*.json",
    "portal_probe.json",
    "smartapply_doctor.json",
)


def _dir_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                pass
    return total


def _iter_cache_targets(root: Path) -> tuple[list[Path], list[Path]]:
    dirs: list[Path] = []
    files: list[Path] = []
    for name in (".mypy_cache", ".ruff_cache", ".pytest_cache"):
        cand = root / name
        if cand.is_dir():
            dirs.append(cand)
    backups = root / "backups"
    if backups.is_dir() and not any(backups.iterdir()):
        dirs.append(backups)

    for cur, subdirs, filenames in os.walk(root):
        cur_path = Path(cur)
        subdirs[:] = [d for d in subdirs if d not in _SKIP_TREE_PARTS and not d.startswith(".mypy") and not d.startswith(".ruff")]
        if "__pycache__" in subdirs:
            dirs.append(cur_path / "__pycache__")
            subdirs.remove("__pycache__")
        for fn in filenames:
            if fn == ".DS_Store" or fn.endswith((".pyc", ".pyo")):
                files.append(cur_path / fn)
    return dirs, files


def run_cleanup(
    root: Path = ROOT_DIR,
    *,
    apply: bool = False,
    keep_runs: int = 50,
    keep_days: int = 1,
    trim_dump_mb: float = 1.0,
    trim_dump_lines: int = 500,
    now_ts: float | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Scan (and with apply=True clean) caches, expired claims, old run logs, and oversized debug dumps."""
    now = now_ts if now_ts is not None else time.time()
    today_date = today or date.today()
    today_compact = today_date.strftime("%Y%m%d")
    cutoff_run_ts = now - max(0, keep_days) * 86400

    cache_dirs, cache_files = _iter_cache_targets(root)
    logs_dir = root / "logs"

    # Expired company claims (> CLAIM_TTL_SECONDS)
    expired_claims: list[Path] = []
    claims_dir = logs_dir / "company_claims"
    if claims_dir.is_dir():
        for entry in claims_dir.iterdir():
            if entry.is_file():
                try:
                    if (now - entry.stat().st_mtime) > CLAIM_TTL_SECONDS:
                        expired_claims.append(entry)
                except OSError:
                    pass

    # Old per-run logs (keep newest `keep_runs` AND anything within `keep_days`)
    old_runs: list[Path] = []
    runs_dir = logs_dir / "runs"
    if runs_dir.is_dir():
        run_files = [p for p in runs_dir.iterdir() if p.is_file()]
        run_files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
        for idx, p in enumerate(run_files):
            if idx < keep_runs:
                continue
            try:
                if p.stat().st_mtime < cutoff_run_ts:
                    old_runs.append(p)
            except OSError:
                pass

    # Old daily runner logs & one-off probes
    old_logs: list[Path] = []
    if logs_dir.is_dir():
        for p in logs_dir.glob("runner-*.log"):
            stem_date = p.stem.replace("runner-", "").split("-")[0]
            if stem_date.isdigit() and len(stem_date) == 8 and stem_date < today_compact:
                old_logs.append(p)
        for pattern in _STALE_PROBE_GLOBS:
            old_logs.extend(logs_dir.glob(pattern))

    # Oversized debug dump (trim tail rather than deleting latest diagnostics)
    dump_path = logs_dir / "zr_modal_dump.json"
    trim_bytes = 0
    will_trim_dump = False
    if dump_path.is_file():
        size = dump_path.stat().st_size
        if size > int(trim_dump_mb * 1024 * 1024):
            will_trim_dump = True
            trim_bytes = size

    reclaim_bytes = (
        sum(_dir_size(d) for d in cache_dirs)
        + sum(_dir_size(f) for f in cache_files)
        + sum(_dir_size(f) for f in expired_claims)
        + sum(_dir_size(f) for f in old_runs)
        + sum(_dir_size(f) for f in old_logs)
    )

    if apply:
        for d in cache_dirs:
            shutil.rmtree(d, ignore_errors=True)
        for f in (*cache_files, *expired_claims, *old_runs, *old_logs):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
        if will_trim_dump:
            try:
                lines = dump_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                tail = "\n".join(lines[-trim_dump_lines:]) + ("\n" if lines else "")
                tmp = dump_path.with_suffix(".tmp")
                tmp.write_text(tail, encoding="utf-8")
                os.replace(tmp, dump_path)
                trim_bytes = max(0, trim_bytes - dump_path.stat().st_size)
            except OSError:
                trim_bytes = 0

    return {
        "applied": apply,
        "cache_dirs": len(cache_dirs),
        "cache_files": len(cache_files),
        "expired_claims": len(expired_claims),
        "old_runs": len(old_runs),
        "old_logs": len(old_logs),
        "trimmed_zr_modal_dump": will_trim_dump,
        "reclaimed_bytes": reclaim_bytes + (trim_bytes if apply else 0),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Clean caches, expired company claims, and old runtime logs.")
    ap.add_argument("--apply", action="store_true", help="Actually delete/trim files (default is dry-run).")
    ap.add_argument("--keep-runs", type=int, default=50, help="Keep at least this many recent logs/runs files.")
    ap.add_argument("--keep-days", type=int, default=1, help="Delete logs/runs older than N days beyond keep-runs.")
    args = ap.parse_args()
    res = run_cleanup(apply=bool(args.apply), keep_runs=args.keep_runs, keep_days=args.keep_days)
    mb = res["reclaimed_bytes"] / (1024 * 1024)
    mode = "APPLIED" if res["applied"] else "DRY-RUN"
    print(
        f"[cleanup:{mode}] cache_dirs={res['cache_dirs']} cache_files={res['cache_files']} "
        f"expired_claims={res['expired_claims']} old_runs={res['old_runs']} "
        f"old_logs={res['old_logs']} trim_dump={res['trimmed_zr_modal_dump']} (~{mb:.2f} MB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
