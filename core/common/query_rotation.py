"""Deterministic query rotation across paginated job-board searches.

Problem: a driver that walks every page of query #1 before touching query #2
spends its whole retrieval budget on the first queries. When those queries
return only already-seen companies (ZipRecruiter company guard), every later
query is starved: 100/100 examined are skipped and unique jobs per 100
examined collapses.

Fix: rotate queries page-by-page (round-robin across queries, then next page),
starting each run at a persisted offset so restarts and repeated runs share
the budget fairly. Ties resolve deterministically by original query index.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

DEFAULT_CURSOR_FILE = "queue_state.query_cursor.json"


def rotate_queries(queries: list[str], offset: int) -> list[str]:
    """Rotate the query order deterministically; ties keep original order."""
    unique: list[str] = []
    seen: set[str] = set()
    for q in queries:
        text = str(q).strip()
        if text and text not in seen:
            seen.add(text)
            unique.append(text)
    if not unique:
        return []
    shift = int(offset) % len(unique)
    return unique[shift:] + unique[:shift]


def rotated_steps(queries: Iterable[str], max_pages: int, offset: int = 0) -> list[tuple[str, int]]:
    """Round-robin plan: every query gets page 1 before any query gets page 2."""
    ordered = rotate_queries(list(queries), offset)
    pages = max(1, int(max_pages))
    return [(kw, page) for page in range(1, pages + 1) for kw in ordered]


def next_offset(current_offset: int, n_queries: int) -> int:
    if n_queries <= 0:
        return 0
    return (int(current_offset) + 1) % n_queries


def yield_summary(
    *,
    examined: int,
    unique_new: int,
    eligible: int,
    skipped: int,
    held: int = 0,
) -> dict[str, Any]:
    """Per-100-examined rates with explicit denominators (None when empty)."""

    def per_100(value: int) -> float | None:
        if examined <= 0:
            return None
        return round(value * 100.0 / examined, 2)

    return {
        "examined": examined,
        "unique_new": unique_new,
        "eligible": eligible,
        "skipped": skipped,
        "held": held,
        "unique_per_100": per_100(unique_new),
        "eligible_per_100": per_100(eligible),
        "skipped_per_100": per_100(skipped),
        "held_per_100": per_100(held),
    }


class QueryRotationCursor:
    """Persisted round-robin cursor isolated per platform/candidate file."""

    def __init__(self, path: str | Path | None, platform: str = "ziprecruiter") -> None:
        self.path = Path(path or DEFAULT_CURSOR_FILE)
        self.platform = platform

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write(self, payload: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + f".tmp.{os.getpid()}")
            tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def state(self) -> dict[str, Any]:
        node = self._read().get(self.platform)
        return node if isinstance(node, dict) else {}

    def claim_next_offset(self, n_queries: int) -> int:
        """Return the offset to use for this run and persist the next offset."""
        current = int(self.state().get("offset") or 0)
        if n_queries <= 0:
            return 0
        offset = current % n_queries
        payload = self._read()
        payload[self.platform] = {
            **self.state(),
            "offset": next_offset(offset, n_queries),
            "n_queries": n_queries,
            "started_at": time.time(),
        }
        self._write(payload)
        return offset

    def record_progress(self, query: str, page: int) -> None:
        payload = self._read()
        payload[self.platform] = {
            **self.state(),
            "last_query": str(query),
            "last_page": int(page),
            "progress_at": time.time(),
        }
        self._write(payload)
