"""Page-loss handling for long browser runs (Indeed and friends).

A ``TargetClosedError`` in a long apply loop means the *page* or the *browser*
died — it is not an application failure. Marking the remaining items failed
both corrupts the counts and hides pending work (76 bogus failures were logged
this way when the shared browser was closed once).

This module provides:

* ``is_closed_error`` — recognises closed-target errors from a live exception
  or a recorded error string;
* ``page_loss_kind`` — distinguishes an open page, a closed tab (context
  alive) and a closed browser;
* ``classify_item_exception`` — maps an exception to an outcome: stop the run
  (pre-submit), mark the item ``submission_unknown`` (post-submit), or fail
  the single item;
* ``PageCheckpoint`` — atomic per-item checkpoint so a crash or page loss can
  never re-trigger a possibly-submitted item on the next run.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

CLOSED_MARKERS = (
    "targetclosederror",
    "target page, context or browser has been closed",
    "browser has been closed",
    "context or browser has been closed",
    "target closed",
    "has been closed",
)

# Statuses that must never be attempted again automatically.
DONE_STATUSES = {"submitted", "submission_unknown"}
# Items that were mid-flight / interrupted by page loss: skipped on restart and
# left for review rather than retried blindly.
UNRESOLVED_STATUSES = {"in_progress", "page_closed"}


def is_closed_error(exc: BaseException | str) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in CLOSED_MARKERS)


def page_loss_kind(page: Any) -> str:
    """Return 'open', 'tab_closed' or 'browser_closed' for a duck-typed page."""
    try:
        closed = bool(page.is_closed())
    except Exception:
        return "browser_closed"
    if not closed:
        return "open"
    try:
        _ = page.context.pages
        return "tab_closed"
    except Exception:
        return "browser_closed"


def classify_item_exception(
    exc: BaseException, *, maybe_submitted: bool = False
) -> dict[str, Any]:
    """Decide what a single item's exception means.

    * closed target, post-submit → ``mark_unknown`` (never retry) and stop;
    * closed target, pre-submit → ``stop`` the run, leave the item pending;
    * anything else → ``failed`` for this item only.
    """
    if is_closed_error(exc):
        if maybe_submitted:
            return {
                "action": "mark_unknown",
                "status": "submission_unknown",
                "reason": "page_closed_after_submit",
                "stop_run": True,
            }
        return {
            "action": "stop",
            "status": "pending",
            "reason": "page_closed_pre_submit",
            "stop_run": True,
        }
    text = (str(exc).splitlines() or [""])[0][:180] or exc.__class__.__name__
    return {"action": "failed", "status": "failed", "reason": text, "stop_run": False}


class PageCheckpoint:
    """Atomic JSON checkpoint: ``{platform: {"items": {key: {...}}}}``."""

    def __init__(self, path: str | Path, platform: str = "indeed") -> None:
        self.path = Path(path)
        self.platform = platform
        self._data = self._read()

    def _read(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _items(self) -> dict[str, Any]:
        node = self._data.setdefault(self.platform, {})
        if not isinstance(node, dict):
            node = {}
            self._data[self.platform] = node
        items = node.setdefault("items", {})
        if not isinstance(items, dict):
            items = {}
            node["items"] = items
        return items

    def _flush(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + f".tmp.{os.getpid()}")
            tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def load(self) -> None:
        self._data = self._read()

    def mark(self, key: str, status: str, **meta: Any) -> None:
        jk = str(key or "").strip()
        if not jk:
            return
        items = self._items()
        entry = dict(items.get(jk) or {})
        entry.update({"status": str(status), "updated_at": time.time()})
        for k, v in meta.items():
            if v is not None:
                entry[k] = v
        items[jk] = entry
        self._flush()

    def status(self, key: str) -> str:
        entry = (self._items().get(str(key)) or {})
        return str(entry.get("status") or "")

    def ids_with(self, statuses: set[str]) -> set[str]:
        return {
            str(k)
            for k, v in self._items().items()
            if str((v or {}).get("status") or "") in statuses
        }

    def done_ids(self) -> set[str]:
        return self.ids_with(DONE_STATUSES)

    def unresolved_ids(self) -> set[str]:
        return self.ids_with(UNRESOLVED_STATUSES)

    def skip_ids(self) -> set[str]:
        """Items a restart must not re-attempt (done or interrupted)."""
        return self.done_ids() | self.unresolved_ids()
