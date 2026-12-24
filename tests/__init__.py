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
# Engine execution metrics must never be polluted by test runs (real metrics live in the
# working root's logs/browser/engine_metrics.jsonl and feed the dashboard/independence report).
os.environ.setdefault("MK_ENGINE_METRICS", str(_TEST_ROOT / "logs" / "engine_metrics.jsonl"))
# Tab registry state must never be shared with the developer working tree either, and the
# harness must not exhaust real tab limits just by running many mocked get_context tests.
os.environ.setdefault("MK_TAB_STATE_ROOT", str(_TEST_ROOT))
os.environ.setdefault("MK_TAB_MAX_APPLICATION_TABS", "200")
os.environ.setdefault("MK_TAB_MAX_DISCOVERY_TABS", "50")
os.environ.setdefault("MK_TAB_MAX_REGULAR_TABS", "200")
os.environ.setdefault("MK_TAB_MAX_POPUPS", "50")
os.environ.setdefault("MK_TAB_MAX_GLOBAL_REGULAR", "500")
os.environ.setdefault("MK_TAB_MAX_GLOBAL_MANAGED", "1000")


def _cleanup() -> None:
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)


atexit.register(_cleanup)
