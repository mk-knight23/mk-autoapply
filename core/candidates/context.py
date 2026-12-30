"""CandidateContext and strict workspace path isolation helpers."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OWNER_CANDIDATE_ID = "MK-0001"
HARD_BLOCK_STATUSES = frozenset({"revoked", "suspended", "archived"})
VALID_AUTH_MODES = frozenset({"candidate_signed", "owner_attested"})
_CANDIDATE_ID_RE = re.compile(r"^MK-\d{4,6}$")


def validate_candidate_id(candidate_id: str) -> str:
    """Validate and normalize a permanent candidate identifier (e.g. MK-0001)."""
    cleaned = str(candidate_id or "").strip().upper()
    if not _CANDIDATE_ID_RE.match(cleaned):
        raise ValueError(f"Invalid candidate ID {candidate_id!r}; expected format MK-0001.")
    return cleaned


def safe_resolve_under(base_dir: Path | str, *parts: str) -> Path:
    """Resolve child path under base_dir, rejecting path traversal or escaping symlinks."""
    base = Path(base_dir).resolve()
    target = base
    for part in parts:
        raw = str(part or "").strip()
        if not raw or raw in {".", ".."} or "/" in raw or "\\" in raw:
            raise ValueError(f"Unsafe path component {part!r} for base {base}")
        target = target / raw
    resolved = target.resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"Path {resolved} escapes base directory {base}") from exc
    return resolved


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


@dataclass(frozen=True)
class CandidateContext:
    """Immutable execution context binding every path and policy to one candidate."""

    candidate_id: str
    workspace_dir: Path
    is_owner: bool
    display_name: str
    authorization_status: str
    live_apply_allowed: bool
    cdp_port: int
    profile_path: Path
    preferences_path: Path
    answers_path: Path
    authorization_path: Path
    resumes_dir: Path
    cover_letters_dir: Path
    browser_data_dir: Path
    queues_dir: Path
    queue_state_path: Path
    csv_path: Path
    logs_dir: Path
    unknown_questions_path: Path
    claims_dir: Path
    evidence_dir: Path
    reports_dir: Path
    stop_file: Path
    default_resume_path: Path

    @classmethod
    def from_workspace(
        cls,
        candidate_id: str,
        workspace_dir: Path | str,
        *,
        is_owner: bool = False,
        display_name: str = "",
        authorization_status: str = "pending",
        live_apply_allowed: bool = False,
        cdp_port: int = 9222,
    ) -> CandidateContext:
        """Construct an isolated CandidateContext rooted inside `workspace_dir`."""
        cid = validate_candidate_id(candidate_id)
        ws = Path(workspace_dir).resolve()
        logs = ws / "logs"
        resumes = ws / "resumes"
        return cls(
            candidate_id=cid,
            workspace_dir=ws,
            is_owner=bool(is_owner),
            display_name=display_name or cid,
            authorization_status=str(authorization_status or "pending").strip().lower(),
            live_apply_allowed=bool(live_apply_allowed),
            cdp_port=int(cdp_port),
            profile_path=ws / "profile.json",
            preferences_path=ws / "preferences.json",
            answers_path=ws / "answers.json",
            authorization_path=ws / "authorization.json",
            resumes_dir=resumes,
            cover_letters_dir=ws / "cover_letters",
            browser_data_dir=ws / "browser_data",
            queues_dir=ws / "queues",
            queue_state_path=ws / "queue_state.json",
            csv_path=ws / "applications.csv",
            logs_dir=logs,
            unknown_questions_path=logs / "unknown_questions.json",
            claims_dir=logs / "company_claims",
            evidence_dir=logs / "evidence",
            reports_dir=ws / "reports",
            stop_file=ws / "STOP",
            default_resume_path=resumes / "default.pdf",
        )

    @classmethod
    def for_legacy_owner(
        cls,
        repo_root: Path | str = ".",
        *,
        cdp_port: int = 9222,
    ) -> CandidateContext:
        """Construct legacy MK-0001 context mapped onto existing repository-root files."""
        root = Path(repo_root).resolve()
        logs = root / "logs"
        prof = _read_json_dict(root / "profile.json")
        name = str(prof.get("fullName") or "").strip() or "Owner (MK-0001)"
        return cls(
            candidate_id=OWNER_CANDIDATE_ID,
            workspace_dir=root,
            is_owner=True,
            display_name=name,
            authorization_status="approved",
            live_apply_allowed=True,
            cdp_port=int(cdp_port),
            profile_path=root / "profile.json",
            preferences_path=root / "config.yaml",
            answers_path=root / "answers.json",
            authorization_path=root / "authorization.json",
            resumes_dir=root / "resumes",
            cover_letters_dir=logs / "cover_letters",
            browser_data_dir=root / "user_data",
            queues_dir=root / "queue",
            queue_state_path=root / "queue_state.json",
            csv_path=root / "applications.csv",
            logs_dir=logs,
            unknown_questions_path=logs / "unknown_questions.json",
            claims_dir=logs / "company_claims",
            evidence_dir=logs / "evidence",
            reports_dir=logs / "reports",
            stop_file=root / "STOP",
            default_resume_path=root / "resume.pdf",
        )

    def ensure_directories(self) -> None:
        """Create isolated workspace subdirectories with owner-only permissions on POSIX."""
        dirs = (
            self.workspace_dir,
            self.resumes_dir,
            self.cover_letters_dir,
            self.browser_data_dir,
            self.queues_dir,
            self.logs_dir,
            self.claims_dir,
            self.evidence_dir,
            self.reports_dir,
        )
        for directory in dirs:
            directory.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                try:
                    os.chmod(directory, 0o700)
                except OSError:
                    pass

    def is_stopped(self, global_root: Path | str | None = None) -> bool:
        """Return True if STOP, PAUSE, or MK_PAUSE=1 is active in candidate or global root."""
        from core.common.pause import is_paused

        return is_paused(self.stop_file, global_root if global_root is not None else self.workspace_dir)

    def load_account_holds(self, global_root: Path | str | None = None) -> set[str]:
        """Return held platform names from candidate account-holds.json (or owner global root)."""
        candidates = [self.workspace_dir / "account-holds.json"]
        if self.is_owner and global_root is not None:
            candidates.append(Path(global_root) / "account-holds.json")
        held: set[str] = set()
        for path in candidates:
            if path.is_file():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        held.update(str(item).strip().lower() for item in data if str(item).strip())
                except (OSError, json.JSONDecodeError):
                    pass
        return held

    def load_authorization(self) -> dict[str, Any]:
        """Load authorization.json if present."""
        return _read_json_dict(self.authorization_path)

    def authorization_is_valid(self) -> tuple[bool, str]:
        """Check candidate authorization status, revocation markers, mode, and optional expiration."""
        if self.authorization_status in HARD_BLOCK_STATUSES:
            return False, f"authorization_{self.authorization_status}"
        if self.is_owner and not self.authorization_path.exists():
            return True, "owner_default"
        auth = self.load_authorization()
        auth_status = str(auth.get("status") or "").strip().lower()
        if auth_status in HARD_BLOCK_STATUSES:
            return False, f"authorization_{auth_status}"
        if str(auth.get("revokedAt") or "").strip():
            return False, "authorization_revoked"
        consent = auth.get("candidateConsent")
        if isinstance(consent, dict) and str(consent.get("status") or "").strip().lower() == "revoked":
            return False, "authorization_revoked"
        status = auth_status or self.authorization_status or "pending"
        if status != "approved":
            return False, f"authorization_{status}"
        raw_mode = auth.get("authorizationMode")
        mode = ""
        if raw_mode is not None and str(raw_mode).strip() != "":
            mode = str(raw_mode).strip().lower()
            if mode not in VALID_AUTH_MODES:
                return False, "authorization_invalid_mode"
        expires_at = str(auth.get("expiresAt") or "").strip()
        if expires_at:
            try:
                exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) > exp_dt:
                    return False, "authorization_expired"
            except ValueError:
                return False, "authorization_invalid_expiry"
        return True, ("owner_attested" if mode == "owner_attested" else "approved")

    def can_submit(self, *, send: bool = False, global_root: Path | str | None = None) -> tuple[bool, str]:
        """Verify whether live submission (--send) is permitted for this candidate."""
        if not send:
            return True, "dry_run"
        if not self.live_apply_allowed:
            return False, "live_apply_restricted_to_dry_run"
        ok, reason = self.authorization_is_valid()
        if not ok:
            return False, reason
        if self.is_stopped(global_root):
            return False, "candidate_stopped"
        # Approval alone does not yet establish the required identity, browser,
        # resume, scope and per-submission limit checks for another person. A
        # non-owner candidate becomes live-capable only when the owner has recorded
        # an explicit, candidate-bound ``ownerVerifiedLive`` marker in that
        # candidate's authorization.json (identity, browser, resume, scope and
        # limits verified). Missing/mismatched markers stay dry-run only.
        if not self.is_owner or self.candidate_id != OWNER_CANDIDATE_ID:
            auth = self.load_authorization()
            auth_cid = str(auth.get("candidateId") or "").strip().upper()
            if auth_cid != self.candidate_id or not bool(auth.get("ownerVerifiedLive")):
                return False, "non_owner_submission_not_verified"
            mode = str(auth.get("authorizationMode") or "").strip().lower()
            if mode == "owner_attested":
                att = auth.get("ownerAttestation")
                if not isinstance(att, dict):
                    return False, "owner_attestation_missing"
                attested_by = str(att.get("attestedBy") or "").strip()
                attested_at = str(att.get("attestedAt") or "").strip()
                if not attested_by or not attested_at:
                    return False, "owner_attestation_incomplete"
                try:
                    att_dt = datetime.fromisoformat(attested_at.replace("Z", "+00:00"))
                    if att_dt.tzinfo is None:
                        att_dt = att_dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    return False, "owner_attestation_invalid_timestamp"
        return True, "approved"

    def load_profile(self) -> dict[str, Any]:
        """Load this candidate's profile with explicit candidate metadata attached."""
        prof = _read_json_dict(self.profile_path)
        prof["candidateId"] = self.candidate_id
        prof["isOwner"] = self.is_owner
        prof["resumesDir"] = str(self.resumes_dir)
        if not prof.get("resumePath") and self.default_resume_path.is_file():
            prof["resumePath"] = str(self.default_resume_path)
        return prof

    def load_answers(self) -> dict[str, str]:
        """Load this candidate's answer bank without falling back to any other candidate."""
        raw = _read_json_dict(self.answers_path)
        return {str(k): "" if v is None else str(v) for k, v in raw.items()}

    def load_preferences(self) -> dict[str, Any]:
        """Load preferences.json (or empty dict for YAML-based legacy owner)."""
        if self.preferences_path.suffix == ".json":
            return _read_json_dict(self.preferences_path)
        return {}


def apply_candidate_preferences(
    base_config: dict[str, Any],
    preferences: dict[str, Any] | None,
    selected_platforms: list[str] | None = None,
) -> tuple[dict[str, Any], list[str], set[str]]:
    """Merge candidate preferences onto base config cleanly without leaking owner queries or caps.

    Returns ``(effective_config, effective_platforms, excluded_employers_lower)``.
    """
    import copy

    cfg = copy.deepcopy(base_config or {})
    prefs = dict(preferences or {})
    excluded_employers = {
        str(e).strip().lower() for e in (prefs.get("excluded_employers") or []) if str(e).strip()
    }
    if not prefs:
        return cfg, list(selected_platforms or []), excluded_employers

    for k, v in prefs.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k] = {**cfg[k], **v}
        else:
            cfg[k] = v

    raw_roles = prefs.get("target_roles") or prefs.get("targetRoles") or []
    roles = [str(r).strip() for r in raw_roles if str(r).strip()]
    if roles:
        for plat_key in ("ziprecruiter", "indeed", "mygreenhouse", "dice", "builtin"):
            cfg.setdefault(plat_key, {})
            if not (isinstance(prefs.get(plat_key), dict) and prefs[plat_key].get("queries")):
                cfg[plat_key]["queries"] = list(roles)
                cfg[plat_key]["keywords"] = roles[0]
        cfg.setdefault("wellfound", {})
        if not (isinstance(prefs.get("wellfound"), dict) and prefs["wellfound"].get("title_must_contain")):
            cfg["wellfound"]["title_must_contain"] = list(roles)

    raw_countries = prefs.get("target_countries") or []
    if isinstance(raw_countries, list) and raw_countries:
        first_loc = str(raw_countries[0]).strip()
        if first_loc:
            for plat_key in ("ziprecruiter", "indeed", "mygreenhouse"):
                cfg.setdefault(plat_key, {})
                if not (isinstance(prefs.get(plat_key), dict) and prefs[plat_key].get("location")):
                    cfg[plat_key]["location"] = first_loc

    if "remote_only" in prefs:
        rem = bool(prefs["remote_only"])
        for plat_key in ("ziprecruiter", "dice", "builtin"):
            cfg.setdefault(plat_key, {})["remote_only"] = rem
        if rem:
            cfg.setdefault("mygreenhouse", {})["work_type"] = "remote"

    daily_limit = prefs.get("daily_limit")
    if daily_limit is not None:
        try:
            cap = max(0, int(daily_limit))  # 0 = unlimited (owner setting)
            cfg.setdefault("throttle", {})["max_per_day"] = cap
            if cap > 0:
                for plat_key in ("ziprecruiter", "indeed", "mygreenhouse", "ats", "dice", "builtin", "linkedin"):
                    if isinstance(cfg.get(plat_key), dict):
                        cfg[plat_key]["max_per_day"] = min(int(cfg[plat_key].get("max_per_day", cap)), cap)
        except (TypeError, ValueError):
            pass

    eff_platforms = list(selected_platforms or [])
    allowed_raw = prefs.get("allowed_platforms") or prefs.get("preferred_platforms")
    if isinstance(allowed_raw, list) and allowed_raw and eff_platforms:
        allowed_set = {str(p).strip().lower() for p in allowed_raw if str(p).strip()}
        if "all" not in allowed_set:
            eff_platforms = [p for p in eff_platforms if p in allowed_set]

    return cfg, eff_platforms, excluded_employers
