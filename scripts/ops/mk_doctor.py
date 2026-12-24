"""``mk doctor`` — read-only, timeout-bounded, JSON health diagnostics for MK AutoApply.

Usage:
    .venv/bin/python scripts/ops/mk_doctor.py
    .venv/bin/python scripts/ops/mk_doctor.py --json --check candidates --check cdp
    .venv/bin/python scripts/ops/mk_doctor.py --connectors
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.diagnostics.connectors import connector_summary  # noqa: E402
from core.diagnostics.doctor import builtin_checks, run_doctor  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only MK AutoApply diagnostics (never repairs or writes config).")
    ap.add_argument("--json", action="store_true", help="Emit JSON.")
    ap.add_argument("--check", action="append", default=None, help="Run only these checks (repeatable).")
    ap.add_argument("--timeout", type=float, default=6.0, help="Per-check timeout seconds.")
    ap.add_argument("--connectors", action="store_true", help="Include platform connector registry instead of checks.")
    ap.add_argument("--list-checks", action="store_true")
    args = ap.parse_args(argv)

    if args.list_checks:
        print("\n".join(sorted(builtin_checks())))
        return 0
    if args.connectors:
        payload = connector_summary()
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            for row in payload["connectors"]:
                print(f"{row['name']:<16} {row['health']:<10} {row['status']:<26} engines={','.join(row['supported_engines'])}")
        return 0

    report = run_doctor(only=args.check, timeout_sec=args.timeout)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"[mk doctor] read_only={report['read_only']} summary={report['summary']}")
        for c in report["checks"]:
            print(f"  {c['status'].upper():<7} {c['name']:<20} {c['detail']}")
    return 0 if report["summary"].get("fail", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
