"""Test harness containment: redirect logs, evidence, and HOME into a temp directory."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="mk_autoapply_test_"))
(_TEST_ROOT / "home").mkdir(parents=True, exist_ok=True)
(_TEST_ROOT / "logs").mkdir(parents=True, exist_ok=True)
(_TEST_ROOT / "evidence").mkdir(parents=True, exist_ok=True)

os.environ.setdefault("HOME", str(_TEST_ROOT / "home"))
os.environ.setdefault("MK_LOG_DIR", str(_TEST_ROOT / "logs"))
os.environ.setdefault("MK_EVIDENCE_DIR", str(_TEST_ROOT / "evidence"))


def _cleanup() -> None:
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)


atexit.register(_cleanup)
