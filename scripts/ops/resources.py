"""Diagnostic CLI for the adaptive resource governor.

Usage:
    .venv/bin/python scripts/ops/resources.py
    .venv/bin/python scripts/ops/resources.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.orchestration.config import ExecutionConfig  # noqa: E402
from core.orchestration.resources import ResourceGovernor, collect_snapshot  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect host resources and the governor mode.")
    ap.add_argument("--json", action="store_true", help="Machine-readable output (default).")
    args = ap.parse_args(argv)
    del args
    snapshot = collect_snapshot()
    governor = ResourceGovernor.from_execution(ExecutionConfig())
    state = governor.effective_mode(snapshot)
    payload = {
        "state": state,
        "snapshot": snapshot.to_dict(),
        "apply_limit_base3": governor.apply_limit(3),
        "discovery_limit_base3": governor.discovery_limit(3),
        "thresholds": governor.thresholds.__dict__,
    }
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
