"""Atomic cross-process run lock utilities."""

from __future__ import annotations

import atexit
import os
import time
from pathlib import Path


def pid_alive(pid_text: str | int) -> bool:
    """Return True when a recorded lock PID still exists (conservative on PermissionError)."""
    if isinstance(pid_text, int):
        pid = pid_text
    else:
        try:
            pid = int(str(pid_text or "").strip())
        except (TypeError, ValueError):
            return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def acquire_ats_lock(lock_path: str | Path = ".ats_run.lock", max_age_sec: float = 3 * 3600) -> bool:
    """Claim an exclusive ATS run lock atomically using O_CREAT|O_EXCL, reclaiming dead PIDs."""
    lock = Path(lock_path)

    def _try_create() -> bool:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return False
        try:
            os.write(fd, str(os.getpid()).encode())
        finally:
            os.close(fd)
        atexit.register(_release)
        return True

    def _release() -> None:
        try:
            if lock.read_text(encoding="utf-8").strip() == str(os.getpid()):
                lock.unlink()
        except OSError:
            pass

    if _try_create():
        return True

    try:
        age = time.time() - lock.stat().st_mtime
    except OSError:
        age = max_age_sec + 1

    if age < max_age_sec:
        try:
            pid = lock.read_text(encoding="utf-8").strip()
        except OSError:
            pid = "?"
        if not pid_alive(pid):
            try:
                lock.unlink()
            except OSError:
                pass
            if _try_create():
                return True
        print(f"Another ATS run is already active (pid {pid}). Refusing to start.")
        return False

    try:
        lock.unlink()
    except OSError:
        pass
    if _try_create():
        return True
    print("Another ATS run claimed the lock first. Refusing to start.")
    return False

def ats_lock_path(ats_family: str | None, candidate_id: str | None = None) -> str:
    """Per-candidate (and per-family) ATS run lock so two candidates can run concurrently."""
    family = str(ats_family or "").strip().lower() or None
    cid = str(candidate_id or "").strip().upper() or None
    if cid and family:
        return f".ats_run_{cid}_{family}.lock"
    if cid:
        return f".ats_run_{cid}.lock"
    if family:
        return f".ats_run_{family}.lock"
    return ".ats_run.lock"
