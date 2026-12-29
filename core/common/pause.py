"""Read-only dispatch and submission checks. Never cache a marker between actions."""

from __future__ import annotations

import os
from pathlib import Path


def marker_active(path: Path) -> bool:
    """A dangling symlink or an unreadable control is a hold, not clearance."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return True


def is_paused(stop_file: Path | str | None = None, global_root: Path | str | None = None) -> bool:
    """Check global and candidate controls, including inherited CLI worker state."""
    if os.environ.get("MK_PAUSE", "").strip().lower() not in ("", "0", "false", "off", "no"):
        return True
    try:
        root = Path(global_root) if global_root is not None else Path.cwd()
        if marker_active(root / "STOP") or marker_active(root / "PAUSE"):
            return True
        candidate = stop_file if stop_file is not None else os.environ.get("MK_CANDIDATE_STOP_FILE")
        if candidate is None:
            return False
        path = Path(candidate)
        return not path.parent.is_dir() or marker_active(path) or marker_active(path.parent / "PAUSE")
    except (OSError, ValueError):
        return True
