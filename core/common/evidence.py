"""Per-submission evidence capture: screenshot + append-only index.

Borrowed from AIHawk's "keeps the answer: what each page said, with a screenshot,
for every application". The CSV ledger already stores the confirmation reason;
this stores the visual proof beside it so an ambiguous or later-disputed
submission can be reconciled from local evidence alone.

Best-effort and never raises. Disable with ``MK_EVIDENCE=0``; redirect with
``MK_EVIDENCE_DIR``.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_DIR = "logs/evidence"


def _evidence_dir() -> Path:
    return Path(os.environ.get("MK_EVIDENCE_DIR") or DEFAULT_DIR)


def save_submission_evidence(page: Any, url: str, platform: str, reason: str = "") -> str | None:
    """Screenshot the current page into logs/evidence and index it. Returns the path."""
    if os.environ.get("MK_EVIDENCE") == "0":
        return None
    try:
        out_dir = _evidence_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1((url or "").encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fname = f"{platform or 'unknown'}-{digest}-{stamp}.png"
        path = out_dir / fname
        page.screenshot(path=str(path), full_page=False, timeout=5000)
        index = out_dir / "index.jsonl"
        row = {
            "at": stamp,
            "platform": platform,
            "url": url,
            "reason": reason,
            "file": str(path),
        }
        with index.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return str(path)
    except Exception:
        return None
