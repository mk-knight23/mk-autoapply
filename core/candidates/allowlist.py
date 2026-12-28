"""Explicit campaign allowlist: the only candidates that may be scheduled or auto-submitted.

The owner (MK-0001) is excluded from new campaigns until explicitly restored. An allowlist
file at ``<data_dir>/campaign_allowlist.json`` (``{"allowed": ["MK-0002", ...]}``) is enforced by
the scheduler, shared-job distribution and ``scripts/run.py``. ``MK_CAMPAIGN_ALLOWLIST`` (comma
separated ids) overrides the file. When no allowlist is configured the engine behaves as before;
a configured allowlist fails closed if it cannot be read.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ALLOWLIST_FILENAME = "campaign_allowlist.json"


def allowlist_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / ALLOWLIST_FILENAME


def load_allowlist(data_dir: Path | str | None) -> set[str] | None:
    """Return the allowed candidate-id set, or None when no allowlist is configured."""
    env = str(os.environ.get("MK_CAMPAIGN_ALLOWLIST") or "").strip()
    if env:
        return {part.strip() for part in env.split(",") if part.strip()}
    if data_dir is None:
        return None
    path = allowlist_path(data_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return set()  # configured but unreadable -> fail closed
    allowed = data.get("allowed") if isinstance(data, dict) else None
    if not isinstance(allowed, list):
        return set()
    return {str(item).strip() for item in allowed if str(item).strip()}


def is_candidate_allowed(data_dir: Path | str | None, candidate_id: str) -> bool:
    allowed = load_allowlist(data_dir)
    if allowed is None:
        return True
    return str(candidate_id) in allowed

def is_candidate_blocked(data_dirs, candidate_id: str) -> bool:
    """True when any inspected data root carries an allowlist that excludes the candidate."""
    for data_dir in data_dirs or ():
        if not data_dir:
            continue
        allowed = load_allowlist(data_dir)
        if allowed is not None and str(candidate_id) not in allowed:
            return True
    return False
