"""Workspace & runtime hygiene utility — clean caches, expired claims, old run logs,
oversized debug dumps, old ``.bak-*`` files and disposable Chrome caches of closed profiles.

Dry-run by default; pass ``--apply`` to delete/trim files. Never removes candidate data
(``profile.json``, ``answers.json``, ``applications.csv``, ``config.yaml``, ``queue_state.json``,
``resumes/``, ``user_data/``, ``queue/``, ``logs/evidence/``, ``logs/unknown_questions.json``,
``STOP``) or browser authentication state (Cookies, Login Data, Local State, Local Storage,
IndexedDB, Session Storage). Chrome cache pruning only runs for profiles whose Chrome
process is not currently active, and only for an explicit allow-list of disposable cache dirs.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Iterable

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.company_guard import CLAIM_TTL_SECONDS  # noqa: E402

_SKIP_TREE_PARTS = {".venv", "node_modules", ".git", "user_data", "browser_data"}
_STALE_PROBE_GLOBS = (
    "zr_probe_*.log",
    "destination_*.json",
    "portal_probe.json",
    "smartapply_doctor.json",
)

# Relative paths inside a Chrome profile that are safe to delete when the browser is closed.
# NEVER add Cookies, Login Data, Local State, Local Storage, IndexedDB, Session Storage,
# Preferences, Secure Preferences or Service Worker here: those carry login/session state.
BROWSER_CACHE_RELATIVE_DIRS = (
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "Default/ShaderCache",
    "GrShaderCache",
    "ShaderCache",
    "Default/DawnGraphiteCache",
    "Default/DawnWebGPUCache",
)
BROWSER_PROTECTED_NAMES = {
    "cookies",
    "login data",
    "local state",
    "local storage",
    "indexeddb",
    "session storage",
    "preferences",
    "secure preferences",
    "service worker",
}
_CHROME_MAIN_RE = re.compile(
    r"Google Chrome\.app/Contents/MacOS/Google Chrome(?:\s|$)|/google-chrome(?:\s|$)|chromium(?:\s|$)",
    re.I,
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


def active_browser_profiles(ps_output: str | None = None) -> set[str]:
    """Return resolved ``--user-data-dir`` paths of Chrome main processes currently running."""

    text = ps_output
    if text is None:
        try:
            text = subprocess.check_output(["ps", "-axo", "command="], text=True, timeout=5.0)
        except (OSError, subprocess.SubprocessError):
            text = ""
    active: set[str] = set()
    for line in (text or "").splitlines():
        if "--user-data-dir=" not in line:
            continue
        if not _CHROME_MAIN_RE.search(line):
            continue
        m = re.search(r"--user-data-dir=(\S+)", line)
        if not m:
            continue
        raw = m.group(1).strip().strip('"').strip("'")
        try:
            active.add(str(Path(raw).expanduser().resolve()))
        except OSError:
            active.add(raw)
    return active


def _find_browser_profiles(roots: Iterable[Path]) -> list[Path]:
    """Locate Chrome profile dirs for the owner root and candidate workspaces."""

    found: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        try:
            if path.is_dir():
                key = str(path.resolve())
                if key not in seen:
                    seen.add(key)
                    found.append(path)
        except OSError:
            pass

    for root in roots:
        root = Path(root).expanduser()
        # Owner legacy layout: <root>/user_data/Default
        _add(root / "user_data")
        # Candidate workspace: <root>/candidates/<id>/browser_data[/chrome]
        cand_root = root / "candidates"
        if cand_root.is_dir():
            for child in sorted(cand_root.iterdir()):
                if not child.is_dir() or child.name in ("shared", "backups"):
                    continue
                bd = child / "browser_data"
                if bd.is_dir():
                    _add(bd / "chrome")
                    _add(bd)
        # If root is itself a candidate workspace passed directly
        _add(root / "browser_data" / "chrome")
        _add(root / "browser_data")
    return found


def prune_browser_caches(
    profile_dirs: Iterable[Path],
    *,
    active_profiles: set[str],
    apply: bool = False,
) -> dict[str, Any]:
    """Delete only allow-listed Chrome cache dirs inside closed, managed profiles."""

    cache_dirs: list[Path] = []
    skipped_profiles: list[Path] = []
    protected_skipped: list[Path] = []
    bytes_total = 0

    for profile in profile_dirs:
        try:
            resolved_profile = str(profile.resolve())
        except OSError:
            continue
        if resolved_profile in active_profiles:
            skipped_profiles.append(profile)
            continue
        for rel in BROWSER_CACHE_RELATIVE_DIRS:
            target = profile / rel
            try:
                resolved = target.resolve()
            except OSError:
                continue
            # must remain inside this profile and never touch protected names
            if not str(resolved).startswith(resolved_profile + os.sep):
                continue
            if resolved.name.lower() in BROWSER_PROTECTED_NAMES:
                protected_skipped.append(resolved)
                continue
            if target.is_dir() and not target.is_symlink():
                cache_dirs.append(target)
                bytes_total += _dir_size(target)

    if apply:
        for d in cache_dirs:
            shutil.rmtree(d, ignore_errors=True)

    return {
        "browser_cache_dirs": len(cache_dirs),
        "browser_cache_bytes": bytes_total,
        "browser_profiles_skipped_active": len(skipped_profiles),
        "browser_profiles_skipped_active_paths": [str(p) for p in skipped_profiles],
        "browser_protected_skipped": len(protected_skipped),
    }


def _find_old_backup_files(roots: Iterable[Path], *, cutoff_ts: float) -> list[Path]:
    """Find old ``*.bak-*`` files in workspaces/data roots (excluding browser dirs)."""

    old: list[Path] = []
    for root in roots:
        root = Path(root).expanduser()
        if not root.is_dir():
            continue
        for cur, subdirs, files in os.walk(root):
            subdirs[:] = [d for d in subdirs if d not in _SKIP_TREE_PARTS and d not in ("backups", "evidence", "logs")]
            for fn in files:
                if ".bak-" not in fn:
                    continue
                p = Path(cur) / fn
                try:
                    if p.is_file() and not p.is_symlink() and p.stat().st_mtime < cutoff_ts:
                        old.append(p)
                except OSError:
                    continue
    return old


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
    data_roots: list[Path] | str | None = None,
    browser_cache: bool = False,
    keep_backups_days: int = 7,
    active_profiles: set[str] | None = None,
    ps_output: str | None = None,
) -> dict[str, Any]:
    """Scan (and with apply=True clean) caches, expired claims, old logs, old ``.bak-*`` and
    optional disposable Chrome caches for closed profiles."""

    now = now_ts if now_ts is not None else time.time()
    today_date = today or date.today()
    today_compact = today_date.strftime("%Y%m%d")
    cutoff_run_ts = now - max(0, keep_days) * 86400
    cutoff_backup_ts = now - max(0, keep_backups_days) * 86400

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

    # Optional multi-root extras: old .bak-* files + Chrome caches of closed profiles
    if isinstance(data_roots, (str, Path)):
        extra_roots: list[Path] = [Path(data_roots).expanduser()]
    elif data_roots:
        extra_roots = [Path(r).expanduser() for r in data_roots]
    else:
        extra_roots = []
    old_bak_files = _find_old_backup_files([root, *extra_roots], cutoff_ts=cutoff_backup_ts)

    browser_info: dict[str, Any] = {
        "browser_cache_dirs": 0,
        "browser_cache_bytes": 0,
        "browser_profiles_checked": 0,
        "browser_profiles_skipped_active": 0,
        "browser_profiles_skipped_active_paths": [],
        "browser_protected_skipped": 0,
    }
    if browser_cache:
        profiles = _find_browser_profiles([root, *extra_roots])
        active = active_profiles if active_profiles is not None else active_browser_profiles(ps_output)
        browser_info = prune_browser_caches(profiles, active_profiles=active, apply=apply)
        browser_info["browser_profiles_checked"] = len(profiles)

    reclaim_bytes = (
        sum(_dir_size(d) for d in cache_dirs)
        + sum(_dir_size(f) for f in cache_files)
        + sum(_dir_size(f) for f in expired_claims)
        + sum(_dir_size(f) for f in old_runs)
        + sum(_dir_size(f) for f in old_logs)
        + sum(_dir_size(f) for f in old_bak_files)
        + browser_info["browser_cache_bytes"]
    )

    if apply:
        for d in cache_dirs:
            shutil.rmtree(d, ignore_errors=True)
        for f in (*cache_files, *expired_claims, *old_runs, *old_logs, *old_bak_files):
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
        "old_bak_files": len(old_bak_files),
        "trimmed_zr_modal_dump": will_trim_dump,
        **browser_info,
        "reclaimed_bytes": reclaim_bytes + (trim_bytes if apply else 0),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Clean caches, expired company claims, old runtime logs, old .bak files and disposable Chrome caches (dry-run by default).")
    ap.add_argument("--apply", action="store_true", help="Actually delete/trim files (default is dry-run).")
    ap.add_argument("--keep-runs", type=int, default=50, help="Keep at least this many recent logs/runs files.")
    ap.add_argument("--keep-days", type=int, default=1, help="Delete logs/runs older than N days beyond keep-runs.")
    ap.add_argument("--data-root", action="append", default=None, help="Extra private data root(s) to inspect (candidate workspaces). May be repeated.")
    ap.add_argument("--browser-cache", action="store_true", help="Also prune disposable Chrome cache dirs for CLOSED managed profiles (never cookies/logins).")
    ap.add_argument("--keep-backups-days", type=int, default=7, help="Delete *.bak-* files older than N days (default 7).")
    args = ap.parse_args()
    data_roots = list(args.data_root or [])
    if args.browser_cache and not data_roots:
        for candidate_root in (Path.home() / "mk-autoapply-data", Path.home() / ".mk-autoapply-data"):
            if candidate_root.is_dir():
                data_roots.append(str(candidate_root))
    res = run_cleanup(
        apply=bool(args.apply),
        keep_runs=args.keep_runs,
        keep_days=args.keep_days,
        data_roots=data_roots or None,
        browser_cache=bool(args.browser_cache),
        keep_backups_days=args.keep_backups_days,
    )
    mb = res["reclaimed_bytes"] / (1024 * 1024)
    mode = "APPLIED" if res["applied"] else "DRY-RUN"
    print(
        f"[cleanup:{mode}] cache_dirs={res['cache_dirs']} cache_files={res['cache_files']} "
        f"expired_claims={res['expired_claims']} old_runs={res['old_runs']} "
        f"old_logs={res['old_logs']} old_bak={res.get('old_bak_files', 0)} "
        f"browser_caches={res.get('browser_cache_dirs', 0)} "
        f"browser_active_skipped={res.get('browser_profiles_skipped_active', 0)} "
        f"trim_dump={res['trimmed_zr_modal_dump']} (~{mb:.2f} MB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
