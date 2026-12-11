"""Crash-resilient queue state persistence to skip already-processed job IDs."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

_STATE_LOCK = threading.Lock()


class QueueState:
    """Persist completed job IDs per platform in queue_state.json."""

    def __init__(self, path: str = "queue_state.json") -> None:
        self.path = Path(path)
        self.data = self._read_disk()

    def _read_disk(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8")) or {}
        except json.JSONDecodeError:
            return {}

    def completed(self, platform: str) -> set[str]:
        """Return set of completed job IDs for a platform."""
        with _STATE_LOCK:
            self.data = self._read_disk()
            node = self.data.get(platform) or {}
            return {str(jid) for jid in (node.get("completed_ids") or [])}

    def mark_completed(self, platform: str, job_id: str) -> None:
        """Merge latest disk state, record job_id, and write atomically across parallel runners."""
        jid = str(job_id).strip()
        if not jid:
            return
        with _STATE_LOCK:
            latest = self._read_disk()
            node = latest.setdefault(platform, {"last_index": 0, "completed_ids": []})
            if jid not in node["completed_ids"]:
                node["completed_ids"].append(jid)
            node["last_index"] = len(node["completed_ids"])
            self.data = latest
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".queue_state_", suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
                    tmp_fh.write(json.dumps(self.data, indent=2) + "\n")
                os.replace(tmp_name, self.path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
