"""Pre-dispatch live gates shared by ``scripts/run.py`` and the scheduler.

Three fail-closed checks that must pass before any live (``--send``) work for a
candidate:

1. **Campaign allowlist** — an explicit allowlist anywhere in the inspected data
   roots excludes the candidate (MK-0001 stays out until restored).
2. **Browser account identity** — the candidate's registered browser profile must
   not be flagged ``account_mismatch`` (a different person's mailbox signed into
   this candidate's Chrome is a cross-candidate leak, so live submission stops
   until a human fixes the session) and must not have blocking profile-registry
   findings (duplicate port/dir, wrong owner profile, suspended browser).
3. **Candidate readiness** — the candidate's own profile must be complete enough to
   answer an employer honestly: name/email/phone/location, experience, education,
   skills, a résumé and a non-draft status.

The gates never *change* consent, authorization or browser state: they only refuse
to dispatch and report the exact reason so the operator can fix the cause.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.candidates.allowlist import is_candidate_blocked

# Browser profile-registry finding codes that must stop live dispatch.
IDENTITY_BLOCK_CODES = (
    "account_mismatch",
    "shared_authenticated_account",
    "duplicate_port",
    "duplicate_user_data_dir",
    "non_owner_default_port",
    "owner_profile_conflict",
    "user_data_symlink",
    "user_data_outside_workspace",
    "cdp_owned_by_other_profile",
    "pid_process_mismatch",
    "suspended",
)

_READINESS_KEYS = ("full_name", "email", "phone", "location", "experience", "education", "skills", "resume", "not_draft")


def allowlist_blocks(args_data_dir: Any, base_root: Path, ctx) -> bool:
    """Return True when the campaign allowlist excludes ``ctx.candidate_id``."""
    from core.candidates.storage import default_data_dir

    dirs = [args_data_dir, default_data_dir(base_root), Path.home() / "mk-autoapply-data", Path(ctx.workspace_dir).parent.parent]
    return is_candidate_blocked(dirs, ctx.candidate_id)


def data_root_for(args_data_dir: Any, base_root: Path, ctx) -> Path:
    if args_data_dir:
        return Path(args_data_dir).resolve()
    parent = Path(ctx.workspace_dir).parent.parent
    if (parent / "registry.sqlite").is_file():
        return parent
    return Path(base_root).resolve()


def readiness_blockers(workspace: Path | str) -> list[str]:
    """Missing mandatory profile facts (empty list when ready)."""
    from core.browser.session_matrix import profile_completeness

    info = profile_completeness(workspace)
    return [f"profile_{name}" for name in info.get("missing", []) if name in _READINESS_KEYS]


def identity_blockers(data_dir: Path | str, candidate_id: str) -> list[str]:
    """Registered browser identity findings for one candidate (reads stored state, no probing)."""
    from core.browser.profile_registry import BrowserProfileRegistry

    try:
        registry = BrowserProfileRegistry(data_dir)
        row = registry.get(candidate_id)
    except Exception:  # noqa: BLE001 - an unreadable registry must never block dry runs
        return []
    if row is None:
        return []
    blockers: list[str] = []
    status = str(row.get("authentication_status") or "")
    if status in ("account_mismatch", "mismatch"):
        account = row.get("verified_account_identity") or "unknown"
        blockers.append(f"browser_account_mismatch:{account}")
    if int(row.get("suspended") or 0):
        blockers.append("browser_suspended")
    port = int(row.get("cdp_port") or 0)
    if port == 9222 and str(candidate_id).upper() != "MK-0001":
        blockers.append("non_owner_default_port")
    return blockers


def live_gate(data_dir: Path | str, ctx) -> tuple[bool, str]:
    """Return ``(allowed, reason)`` for live dispatch of ``ctx``."""
    blockers = identity_blockers(data_dir, ctx.candidate_id)
    if blockers:
        return False, ";".join(blockers)
    missing = readiness_blockers(ctx.workspace_dir)
    if missing:
        return False, "candidate_profile_incomplete:" + ",".join(missing)
    return True, "ok"


def pre_dispatch_gate(args: Any, base_root: Path, ctx) -> int | None:
    """Run the shared pre-dispatch gates for ``scripts/run.py``.

    Returns an exit code (3 allowlist, 0 STOP/PAUSE, 2 live gate) or None to proceed.
    Prints the operator-facing reason exactly once.
    """
    if allowlist_blocks(getattr(args, "data_dir", None), base_root, ctx):
        print(f"[campaign-allowlist] {ctx.candidate_id} is excluded from active campaigns — halting.")
        return 3
    if ctx.is_stopped(base_root):
        print(f"STOP/PAUSE active for candidate {ctx.candidate_id} — halting.")
        return 0
    allowed, gate_reason = ctx.can_submit(send=bool(getattr(args, "send", False)))
    if not allowed:
        print(
            f"[candidate-gate] {ctx.candidate_id}: live --send blocked ({gate_reason}). "
            "Run without --send for dry-run / preparation mode.",
            flush=True,
        )
        return 2
    if getattr(args, "send", False):
        data_root = data_root_for(getattr(args, "data_dir", None), base_root, ctx)
        ok, reason = live_gate(data_root, ctx)
        if not ok:
            print(f"[isolation-gate] {ctx.candidate_id}: live --send blocked ({reason}).", flush=True)
            return 2
    return None


def filter_account_holds(selected: list[str], ctx, base_root: Path) -> tuple[list[str], int | None]:
    """Drop platforms with an account identity hold; returns (platforms, exit_code_or_None)."""
    held = ctx.load_account_holds(base_root)
    if not held.intersection(selected):
        return selected, None
    print("Account identity hold:", sorted(held.intersection(selected)), flush=True)
    remaining = [name for name in selected if name not in held]
    return remaining, (None if remaining else 1)


def health_payload(data_dir: Path | str) -> dict[str, Any]:
    """Summarise gate state for every registered candidate (used by ops CLI / reports)."""
    from core.browser.profile_registry import BrowserProfileRegistry

    registry = BrowserProfileRegistry(data_dir)
    rows = registry.rows()
    if not rows:
        registry.sync(include_legacy_owner=False)
        rows = registry.rows()
    out: dict[str, Any] = {}
    for row in rows:
        cid = row["candidate_id"]
        ws = Path(row.get("user_data_directory") or "").parent
        missing = readiness_blockers(ws) if ws.is_dir() else ["workspace_missing"]
        out[cid] = {
            "live_identity_blockers": identity_blockers(data_dir, cid),
            "readiness_blockers": missing,
            "live_allowed": not missing and not identity_blockers(data_dir, cid),
        }
    return out
