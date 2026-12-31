"""Platform profile setup / verification CLI — profile first, then apply.

Verifies (and with ``--send`` populates) the candidate profile on every account-based
platform before applications run. Wraps ``core.profile.gate.ensure_platform_profile``
with explicit candidate resolution via ``resolve_candidate_context``.

Usage:
    python scripts/ops/profile_setup.py --candidate MK-0001
    python scripts/ops/profile_setup.py --candidate MK-0002 --platform ziprecruiter,wellfound --send
    python scripts/ops/profile_setup.py --candidate MK-0001 --platform indeed --verify-only --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates.context import HARD_BLOCK_STATUSES
from core.candidates.live_gate import data_root_for, identity_blockers
from core.candidates.storage import resolve_candidate_context
from core.profile.adapters import PROFILE_PLATFORMS
from core.profile.gate import ensure_platform_profile


def _resolve_profile_dir(ctx, requested_dir: str | None) -> str:
    """Return candidate-scoped browser directory, refusing cross-workspace overrides for non-owners."""
    if not requested_dir:
        return str(ctx.browser_data_dir)
    resolved = Path(requested_dir).resolve()
    if not ctx.is_owner:
        try:
            resolved.relative_to(ctx.workspace_dir.resolve())
        except ValueError as exc:
            raise ValueError(
                f"--profile-dir {requested_dir!r} escapes candidate {ctx.candidate_id} workspace "
                f"({ctx.workspace_dir}); refusing cross-candidate browser profile"
            ) from exc
    return str(resolved)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify / populate candidate profiles on each platform (profile-first gate)."
    )
    parser.add_argument(
        "--candidate",
        required=True,
        help="Required candidate ID (e.g. MK-0001, MK-0002). Never silently falls back to MK-0001.",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Candidate registry data directory override (default: MK_DATA_DIR or ../mk-autoapply-data).",
    )
    parser.add_argument(
        "--platform",
        default="all",
        help="Comma-separated platforms or 'all' (" + ", ".join(PROFILE_PLATFORMS) + ").",
    )
    parser.add_argument("--send", action="store_true", help="Actually fill and save missing profile facts (default: verify only).")
    parser.add_argument("--verify-only", action="store_true", help="Do not attempt to populate, even with --send.")
    parser.add_argument(
        "--profile-dir",
        default=None,
        help="Optional Chrome user_data directory override (defaults to candidate's isolated browser_data_dir).",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON results.")
    args = parser.parse_args()

    candidate_id = str(args.candidate or "").strip()
    if not candidate_id:
        parser.error("--candidate must be a non-empty candidate ID (e.g. MK-0001, MK-0002).")

    platforms = [p.strip().lower() for p in str(args.platform).split(",") if p.strip()]
    if "all" in platforms or not platforms:
        platforms = list(PROFILE_PLATFORMS)
    unknown = [p for p in platforms if p not in PROFILE_PLATFORMS]
    if unknown:
        parser.error(f"Unknown platform(s): {', '.join(unknown)}. Choose from {', '.join(PROFILE_PLATFORMS)}")

    data_dir = Path(args.data_dir).resolve() if args.data_dir else None
    try:
        ctx = resolve_candidate_context(candidate_id, repo_root=ROOT_DIR, data_dir=data_dir)
    except (KeyError, ValueError, FileNotFoundError) as exc:
        print(f"[profile] Cannot resolve candidate {candidate_id!r}: {exc}", file=sys.stderr, flush=True)
        return 2

    try:
        profile_dir = _resolve_profile_dir(ctx, args.profile_dir)
    except ValueError as exc:
        print(f"[profile] {exc}", file=sys.stderr, flush=True)
        return 2

    if ctx.is_stopped(ROOT_DIR):
        print(f"[profile] STOP/PAUSE active for candidate {ctx.candidate_id} — halting.", file=sys.stderr, flush=True)
        return 2

    if ctx.authorization_status in HARD_BLOCK_STATUSES:
        print(
            f"[profile] Candidate {ctx.candidate_id} blocked (authorization_{ctx.authorization_status}).",
            file=sys.stderr,
            flush=True,
        )
        return 2

    if not ctx.is_owner and not ctx.profile_path.is_file():
        print(
            f"[profile] Candidate {ctx.candidate_id} profile.json missing at {ctx.profile_path} — failing closed.",
            file=sys.stderr,
            flush=True,
        )
        return 2

    if args.send:
        data_root = data_root_for(data_dir, ROOT_DIR, ctx)
        blockers = identity_blockers(data_root, ctx.candidate_id)
        if blockers:
            print(
                f"[profile] Candidate {ctx.candidate_id} identity gate blocked --send: {';'.join(blockers)}",
                file=sys.stderr,
                flush=True,
            )
            return 2

    profile = ctx.load_profile()
    answers = ctx.load_answers()
    status_path = str(ctx.logs_dir / "profile_status.json")

    results = []
    for plat in platforms:
        st = ensure_platform_profile(
            plat,
            profile=profile,
            answers=answers,
            profile_dir=profile_dir,
            send=bool(args.send),
            allow_populate=not args.verify_only,
            status_path=status_path,
            port=ctx.cdp_port,
        )
        results.append(st)
        if not args.json:
            print(f"[profile] {st.summary()}", flush=True)

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))

    if not args.json:
        ready = sum(1 for r in results if r.ready())
        print(f"\nProfile summary ({ctx.candidate_id}): {ready}/{len(results)} ready")
    return 0 if all(r.ready() for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
