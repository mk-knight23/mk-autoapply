"""Crash-resilient queue state persistence to skip already-processed job IDs."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_STATE_LOCK = threading.Lock()


class QueueState:
    """Persist completed job IDs per platform in queue_state.json with stat caching & O(1) dedupe."""

    def __init__(self, path: str = "queue_state.json") -> None:
        self.path = Path(path)
        self._mtime_ns: int = -1
        self._size: int = -1
        self._completed_sets: dict[str, set[str]] = {}
        self._batch_depth: int = 0
        self.data = self._read_disk()

    def _rebuild_sets(self) -> None:
        self._completed_sets = {
            plat: {str(jid) for jid in (node.get("completed_ids") or [])}
            for plat, node in self.data.items()
            if isinstance(node, dict)
        }

    def _read_disk(self) -> dict[str, dict]:
        if not self.path.exists():
            self._mtime_ns = -1
            self._size = -1
            self.data = {}
            self._completed_sets = {}
            return {}
        try:
            st = self.path.stat()
        except OSError:
            return {}
        if st.st_mtime_ns == self._mtime_ns and st.st_size == self._size and hasattr(self, "data"):
            return self.data
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8")) or {}
        except (OSError, json.JSONDecodeError):
            loaded = {}
        self.data = loaded if isinstance(loaded, dict) else {}
        self._mtime_ns = st.st_mtime_ns
        self._size = st.st_size
        self._rebuild_sets()
        return self.data

    def _flush_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".queue_state_", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
                tmp_fh.write(json.dumps(self.data, indent=2) + "\n")
            os.replace(tmp_name, self.path)
            st = self.path.stat()
            self._mtime_ns = st.st_mtime_ns
            self._size = st.st_size
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @contextmanager
    def batch(self) -> Iterator[QueueState]:
        """Defer disk flushes across a batch of mark_completed() calls, writing atomically on exit."""
        from core.common.filelock import locked_path

        with _STATE_LOCK, locked_path(self.path):
            self._read_disk()
            self._batch_depth += 1
        try:
            yield self
        finally:
            with _STATE_LOCK, locked_path(self.path):
                self._batch_depth = max(0, self._batch_depth - 1)
                if self._batch_depth == 0:
                    self._flush_locked()

    def completed(self, platform: str) -> set[str]:
        """Return set of completed job IDs for a platform."""
        with _STATE_LOCK:
            self._read_disk()
            return set(self._completed_sets.get(platform) or ())

    def mark_completed(self, platform: str, job_id: str) -> None:
        """Merge latest disk state, record job_id, and write atomically across parallel runners."""
        from core.common.filelock import locked_path

        jid = str(job_id).strip()
        if not jid:
            return
        with _STATE_LOCK, locked_path(self.path):
            latest = self._read_disk()
            node = latest.setdefault(platform, {"last_index": 0, "completed_ids": []})
            seen = self._completed_sets.setdefault(
                platform, {str(x) for x in (node.get("completed_ids") or [])}
            )
            if jid not in seen:
                seen.add(jid)
                node["completed_ids"].append(jid)
            node["last_index"] = len(node["completed_ids"])
            self.data = latest
            if self._batch_depth == 0:
                self._flush_locked()
