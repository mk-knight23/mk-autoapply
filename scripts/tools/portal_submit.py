"""RETIRED legacy unattended portal submission script.

This script previously imported the deleted ``smartapply_walk`` module and
bypassed ``CandidateContext``, ``STOP``/``PAUSE`` checks, and
``pre_dispatch_gate``. It is intentionally kept in place (preserving git
history) as a non-executable tombstone that refuses unattended legacy runs.

Use the gated runner instead::

    .venv/bin/python scripts/run.py --candidate <ID> --platform <PLATFORM>
"""

from __future__ import annotations

import sys
from typing import Any, Sequence

RETIREMENT_MESSAGE = (
    "RETIRED: scripts/tools/portal_submit.py is disabled because it imported "
    "the deleted smartapply_walk module and bypassed CandidateContext, "
    "STOP/PAUSE checks, and pre_dispatch_gate.\n"
    "Use the gated runner instead:\n"
    "    scripts/run.py --candidate <ID> --platform <PLATFORM>\n"
)


def press_apply(*args: Any, **kwargs: Any) -> Any:
    """Refuse legacy direct portal apply calls."""
    raise RuntimeError(RETIREMENT_MESSAGE.strip())


def walk_to_submit(*args: Any, **kwargs: Any) -> Any:
    """Refuse legacy unattended submission walks."""
    raise RuntimeError(RETIREMENT_MESSAGE.strip())


def main(argv: Sequence[str] | None = None) -> int:
    """Refuse unattended legacy execution and direct operators to scripts/run.py."""
    del argv
    print(RETIREMENT_MESSAGE, file=sys.stderr, end="")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
