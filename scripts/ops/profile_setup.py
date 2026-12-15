"""Platform profile setup / verification CLI — profile first, then apply.

Verifies (and with ``--send`` populates) the candidate profile on every account-based
platform before applications run. Wraps ``core.profile.gate.ensure_platform_profile``.

Usage:
    python scripts/ops/profile_setup.py                     # verify all platforms (dry-run, no writes)
    python scripts/ops/profile_setup.py --platform ziprecruiter,wellfound --send   # fill & save missing fields
    python scripts/ops/profile_setup.py --platform indeed --verify-only --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.answers import load_answers
from core.profile.adapters import PROFILE_PLATFORMS
from core.profile.gate import ensure_platform_profile


def _load_profile() -> dict:
    p = Path("profile.json")
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify / populate candidate profiles on each platform (profile-first gate).")
    parser.add_argument(
        "--platform",
        default="all",
        help="Comma-separated platforms or 'all' (" + ", ".join(PROFILE_PLATFORMS) + ").",
    )
    parser.add_argument("--send", action="store_true", help="Actually fill and save missing profile facts (default: verify only).")
    parser.add_argument("--verify-only", action="store_true", help="Do not attempt to populate, even with --send.")
    parser.add_argument("--profile-dir", default="./user_data", help="Chrome user_data directory (default: ./user_data).")
    parser.add_argument("--json", action="store_true", help="Print JSON results.")
    args = parser.parse_args()

    platforms = [p.strip().lower() for p in str(args.platform).split(",") if p.strip()]
    if "all" in platforms or not platforms:
        platforms = list(PROFILE_PLATFORMS)
    unknown = [p for p in platforms if p not in PROFILE_PLATFORMS]
    if unknown:
        parser.error(f"Unknown platform(s): {', '.join(unknown)}. Choose from {', '.join(PROFILE_PLATFORMS)}")

    profile = _load_profile()
    try:
        answers = load_answers("answers.json")
    except Exception:
        answers = {}

    results = []
    for plat in platforms:
        st = ensure_platform_profile(
            plat,
            profile=profile,
            answers=answers,
            profile_dir=args.profile_dir,
            send=bool(args.send),
            allow_populate=not args.verify_only,
        )
        results.append(st)
        if not args.json:
            print(f"[profile] {st.summary()}", flush=True)

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))

    if not args.json:
        ready = sum(1 for r in results if r.ready())
        print(f"\nProfile summary: {ready}/{len(results)} ready")
    return 0 if all(r.ready() for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
