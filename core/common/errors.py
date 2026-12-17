"""Structured reporting for exceptions that a flow deliberately ignores.

Silent ``except ...: pass`` handlers hide broken automation: a failed click or
form fill looks identical to a successful no-op. Every intentionally ignored
exception now goes through :func:`record_suppressed`, which appends a compact
JSON line to ``logs/suppressed.jsonl`` (override with ``MK_SUPPRESSED_LOG``)
and keeps an in-process count per scope.

Reporting is best-effort: it never raises into the caller's control flow, and
each distinct scope writes at most 20 events per process so a hot retry loop
cannot flood the log file.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_LOG_BYTES = 5_000_000
MAX_ENTRIES_PER_SCOPE = 20
MAX_MESSAGE_CHARS = 400

_LOCK = threading.Lock()
_COUNTS: Counter[str] = Counter()
_WRITES_PER_SCOPE: Counter[str] = Counter()
_LOG = logging.getLogger("mk_auto_apply.suppressed")


def suppressed_log_path() -> Path:
    """Return the JSONL file used for suppressed-exception records."""
    override = os.environ.get("MK_SUPPRESSED_LOG")
    if override:
        return Path(override)
    return Path("logs") / "suppressed.jsonl"


def record_suppressed(scope: str, exc: BaseException, detail: str = "") -> None:
    """Record an intentionally handled exception without ever raising.

    ``scope`` names the code path (for example ``core.common.form_filler.safe_fill_text``).
    ``detail`` carries optional context such as the field label or job id.
    """
    scope = str(scope or "<unknown>")
    _COUNTS[scope] += 1
    error_type = type(exc).__name__
    message = str(exc)[:MAX_MESSAGE_CHARS]
    try:
        _LOG.debug("%s: %s: %s", scope, error_type, message)
        if _WRITES_PER_SCOPE[scope] >= MAX_ENTRIES_PER_SCOPE:
            return
        path = suppressed_log_path()
        if path.exists() and path.stat().st_size >= MAX_LOG_BYTES:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        record: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "scope": scope,
            "error": error_type,
            "message": message,
        }
        if detail:
            record["detail"] = str(detail)[:MAX_MESSAGE_CHARS]
        line = json.dumps(record, ensure_ascii=False)
        with _LOCK:
            _WRITES_PER_SCOPE[scope] += 1
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except OSError:
        # Observability must never change control flow; the counter still holds the fact.
        _LOG.debug("suppressed-exception log unavailable for %s", scope)


def get_counts() -> dict[str, int]:
    """Return a copy of the in-process suppressed-exception counts by scope."""
    return dict(_COUNTS)


def reset_counts() -> None:
    """Clear in-process counters and per-scope write throttles (used by tests)."""
    _COUNTS.clear()
    _WRITES_PER_SCOPE.clear()
