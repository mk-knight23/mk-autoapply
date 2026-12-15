"""Single authoritative version reader for MK AutoApply.

The repository-root ``VERSION`` file is the only version source of truth. Everything
that displays a version (CLI banner, README badge, website snapshot, package metadata)
is derived from it — use ``scripts/ops/version_sync.py --check`` to verify parity.
"""

from __future__ import annotations

from pathlib import Path

VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


def get_version() -> str:
    """Return the version string from the repo-root VERSION file."""
    try:
        text = VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"
    return text or "0.0.0"


__version__ = get_version()

__all__ = ["VERSION_FILE", "__version__", "get_version"]
