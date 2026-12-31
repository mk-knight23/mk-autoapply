"""SQLite candidate registry, isolated private workspaces, backups, and shared job storage."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from core.candidates.context import (
    OWNER_CANDIDATE_ID,
    CandidateContext,
    safe_resolve_under,
    validate_candidate_id,
)

SCHEMA_VERSION = 1
_ALLOWED_RESUME_EXTS = {".pdf", ".docx"}
_RESUME_VARIANT_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _resume_review_digest(candidate_id: str, resume_path: Path, review: dict[str, Any]) -> str:
    """Bind review to the exact stored document and extracted facts."""
    fields = {key: review.get(key) for key in ("file_name", "variant", "extracted", "missing_fields")}
    payload = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(candidate_id.encode() + b"\0" + resume_path.read_bytes() + b"\0" + payload).hexdigest()


def default_data_dir(repo_root: Path | str = ".") -> Path:
    """Resolve the private multi-candidate data directory outside the git working tree."""
    env_dir = (os.environ.get("MK_DATA_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path(repo_root).resolve().parent / "mk-autoapply-data").resolve()


def candidate_data_roots(repo_root: Path | str = ".") -> list[Path]:
    """Return every candidate data root worth reading: canonical first, then home roots.

    Historical builds wrote candidate workspaces to ``~/.mk-autoapply-data`` or
    ``~/mk-autoapply-data`` while newer code defaults to ``<repo parent>/mk-autoapply-data``
    (or ``$MK_DATA_DIR``).  Listing tools (scheduler, dashboards, migration) should read
    all of them so no candidate vanishes after onboarding.  Deduped, canonical always first.
    """
    canonical = default_data_dir(repo_root)
    roots = [canonical]
    try:
        home = Path.home()
    except Exception:
        return roots
    for cand in (home / ".mk-autoapply-data", home / "mk-autoapply-data"):
        try:
            resolved = cand.resolve()
        except Exception:
            continue
        if resolved == canonical or resolved in roots:
            continue
        if (resolved / "candidates").exists() or (resolved / "registry.sqlite").exists():
            roots.append(resolved)
    return roots


def atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> None:
    """Atomically write UTF-8 text to disk with restrictive permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        if os.name == "posix":
            try:
                os.chmod(tmp_name, mode)
            except OSError:
                pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically serialize JSON with indentation and trailing newline."""
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


class CandidateRegistry:
    """SQLite-backed candidate lifecycle & isolated workspace manager."""

    def __init__(
        self,
        data_dir: Path | str | None = None,
        repo_root: Path | str = ".",
        *,
        create: bool = True,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir else default_data_dir(self.repo_root)
        self.candidates_dir = self.data_dir / "candidates"
        self.shared_dir = self.data_dir / "shared"
        self.backups_dir = self.data_dir / "backups"
        self.db_path = self.data_dir / "registry.sqlite"
        if not create:
            if not self.db_path.is_file():
                raise FileNotFoundError(
                    f"Candidate registry not found at {self.db_path} (refusing to create empty fallback DB)"
                )
            return
        self._init_layout()
        self._init_db()

    def _init_layout(self) -> None:
        for d in (
            self.data_dir,
            self.candidates_dir,
            self.shared_dir,
            self.shared_dir / "public_jobs",
            self.shared_dir / "question_templates",
            self.shared_dir / "platform_metadata",
            self.backups_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL,
                    description TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candidates (
                    candidate_id TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    authorization_status TEXT NOT NULL DEFAULT 'pending',
                    live_apply_allowed INTEGER NOT NULL DEFAULT 0,
                    is_owner INTEGER NOT NULL DEFAULT 0,
                    cdp_port INTEGER NOT NULL DEFAULT 9222,
                    target_roles_json TEXT NOT NULL DEFAULT '[]',
                    daily_limit INTEGER NOT NULL DEFAULT 25,
                    workspace_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    archived_at TEXT DEFAULT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candidate_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    candidate_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (candidate_id) REFERENCES candidates(candidate_id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shared_jobs (
                    job_key TEXT PRIMARY KEY,
                    source_platform TEXT NOT NULL,
                    url TEXT NOT NULL,
                    employer TEXT NOT NULL,
                    employer_domain TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '',
                    remote_eligible INTEGER NOT NULL DEFAULT 0,
                    ats_provider TEXT NOT NULL DEFAULT '',
                    requisition_id TEXT NOT NULL DEFAULT '',
                    career_url TEXT NOT NULL DEFAULT '',
                    discovered_at TEXT NOT NULL,
                    last_verified_at TEXT NOT NULL,
                    expired INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candidate_schedules (
                    candidate_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    allowed_platforms_json TEXT NOT NULL DEFAULT '["ats"]',
                    working_days_json TEXT NOT NULL DEFAULT '["mon","tue","wed","thu","fri"]',
                    start_hour INTEGER NOT NULL DEFAULT 9,
                    end_hour INTEGER NOT NULL DEFAULT 18,
                    timezone TEXT NOT NULL DEFAULT 'UTC',
                    daily_limit INTEGER NOT NULL DEFAULT 25,
                    weekly_limit INTEGER NOT NULL DEFAULT 100,
                    mode TEXT NOT NULL DEFAULT 'dry_run',
                    last_run_at TEXT DEFAULT NULL,
                    last_result_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (candidate_id) REFERENCES candidates(candidate_id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_candidate_events_cid ON candidate_events(candidate_id, created_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_shared_jobs_platform ON shared_jobs(source_platform, expired)"
            )
            row = conn.execute(
                "SELECT version FROM schema_migrations WHERE version = ?", (SCHEMA_VERSION,)
            ).fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                    (SCHEMA_VERSION, _utc_now_iso(), "Initial multi-candidate registry and shared job cache"),
                )
            conn.commit()
        if os.name == "posix" and self.db_path.exists():
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    def _log_event(self, conn: sqlite3.Connection, cid: str, event_type: str, detail: dict[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO candidate_events (candidate_id, event_type, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (cid, event_type, json.dumps(detail or {}, ensure_ascii=False), _utc_now_iso()),
        )

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["target_roles"] = json.loads(d.pop("target_roles_json") or "[]")
        except json.JSONDecodeError:
            d["target_roles"] = []
        d["live_apply_allowed"] = bool(d.get("live_apply_allowed"))
        d["is_owner"] = bool(d.get("is_owner"))
        return d

    def next_candidate_id(self, *, is_owner: bool = False) -> str:
        """Allocate next deterministic MK-XXXX identifier (MK-0001 permanently reserved for owner)."""
        if is_owner:
            return OWNER_CANDIDATE_ID
        with self._connect() as conn:
            rows = conn.execute("SELECT candidate_id FROM candidates").fetchall()
        highest = 1
        for row in rows:
            cid = str(row["candidate_id"])
            if cid.startswith("MK-") and cid[3:].isdigit():
                highest = max(highest, int(cid[3:]))
        return f"MK-{highest + 1:04d}"

    def _allocate_cdp_port(self, is_owner: bool, requested: int | None = None) -> int:
        if requested is not None:
            port = int(requested)
            if not (1024 <= port <= 65535):
                raise ValueError(f"Invalid CDP port {port}")
            return port
        if is_owner:
            return 9222
        with self._connect() as conn:
            rows = conn.execute("SELECT cdp_port FROM candidates").fetchall()
        used = {int(r["cdp_port"]) for r in rows}
        port = 9223
        while port in used:
            port += 1
        return port

    def workspace_for(self, candidate_id: str) -> Path:
        cid = validate_candidate_id(candidate_id)
        return safe_resolve_under(self.candidates_dir, cid)

    def create_candidate(
        self,
        *,
        full_name: str,
        email: str = "",
        candidate_id: str | None = None,
        profile: dict[str, Any] | None = None,
        preferences: dict[str, Any] | None = None,
        answers: dict[str, str] | None = None,
        authorization: dict[str, Any] | None = None,
        is_owner: bool = False,
        live_apply_allowed: bool | None = None,
        cdp_port: int | None = None,
        daily_limit: int = 25,
    ) -> dict[str, Any]:
        """Create a candidate row in registry.sqlite and provision isolated workspace files."""
        clean_name = str(full_name or "").strip()
        if not clean_name:
            raise ValueError("Candidate full_name is required.")
        cid = validate_candidate_id(candidate_id) if candidate_id else self.next_candidate_id(is_owner=is_owner)
        if cid == OWNER_CANDIDATE_ID and not is_owner:
            raise ValueError("MK-0001 is permanently reserved for the primary owner.")
        if is_owner and cid != OWNER_CANDIDATE_ID:
            raise ValueError("Only MK-0001 may be registered as the primary owner.")
        ws = self.workspace_for(cid)
        if is_owner:
            live_allowed = True if live_apply_allowed is None else bool(live_apply_allowed)
            auth_status = str((authorization or {}).get("status") or "approved").strip().lower()
        else:
            # Safety gate: non-owner candidates stay restricted to dry-run until explicitly enabled.
            live_allowed = bool(live_apply_allowed) if live_apply_allowed is not None else False
            auth_status = str((authorization or {}).get("status") or "pending").strip().lower()

        port = self._allocate_cdp_port(is_owner, requested=cdp_port)
        prof_data = dict(profile or {})
        parts = clean_name.split(None, 1)
        prof_data.setdefault("fullName", clean_name)
        prof_data.setdefault("firstName", parts[0])
        prof_data.setdefault("lastName", parts[1] if len(parts) > 1 else "")
        if email:
            prof_data.setdefault("email", email.strip())
        prof_data["candidateId"] = cid

        pref_data = dict(preferences or {})
        target_roles = pref_data.get("target_roles") or prof_data.get("targetRoles") or []
        if not isinstance(target_roles, list):
            target_roles = [str(target_roles)]

        auth_data = dict(authorization or {})
        auth_data.setdefault("candidateId", cid)
        auth_data.setdefault("status", auth_status)
        auth_data.setdefault("liveApplyAllowed", live_allowed)
        auth_data.setdefault("recordedAt", _utc_now_iso())

        ctx = CandidateContext.from_workspace(
            cid,
            ws,
            is_owner=is_owner,
            display_name=clean_name,
            authorization_status=auth_status,
            live_apply_allowed=live_allowed,
            cdp_port=port,
        )
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT 1 FROM candidates WHERE candidate_id = ?", (cid,)).fetchone()
            if existing:
                raise ValueError(f"Candidate {cid} already exists.")
            ctx.ensure_directories()
            atomic_write_json(ctx.profile_path, prof_data)
            atomic_write_json(ctx.preferences_path, pref_data)
            atomic_write_json(ctx.answers_path, dict(answers or {}))
            atomic_write_json(ctx.authorization_path, auth_data)
            if not ctx.queue_state_path.exists():
                atomic_write_json(ctx.queue_state_path, {})
            if not ctx.csv_path.exists():
                atomic_write_text(
                    ctx.csv_path,
                    "timestamp,platform,job_id,title,company,url,status,reason,application_id\n",
                )
            conn.execute(
                """
                INSERT INTO candidates (
                    candidate_id, full_name, email, status, authorization_status,
                    live_apply_allowed, is_owner, cdp_port, target_roles_json,
                    daily_limit, workspace_path, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    clean_name,
                    str(prof_data.get("email") or email or "").strip(),
                    "active",
                    auth_status,
                    1 if live_allowed else 0,
                    1 if is_owner else 0,
                    port,
                    json.dumps(target_roles),
                    int(daily_limit),
                    str(ws),
                    now,
                    now,
                ),
            )
            self._log_event(conn, cid, "created", {"is_owner": is_owner, "cdp_port": port})
            conn.commit()
        return self.get_candidate(cid)

    def get_candidate(self, candidate_id: str) -> dict[str, Any]:
        cid = validate_candidate_id(candidate_id)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM candidates WHERE candidate_id = ?", (cid,)).fetchone()
        if not row:
            raise KeyError(f"Candidate not found: {cid}")
        return self._row_to_dict(row)

    def list_candidates(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if include_archived:
                rows = conn.execute("SELECT * FROM candidates ORDER BY candidate_id ASC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM candidates WHERE status != 'archived' ORDER BY candidate_id ASC"
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_context(self, candidate_id: str) -> CandidateContext:
        rec = self.get_candidate(candidate_id)
        return CandidateContext.from_workspace(
            rec["candidate_id"],
            rec["workspace_path"],
            is_owner=rec["is_owner"],
            display_name=rec["full_name"],
            authorization_status=rec["authorization_status"],
            live_apply_allowed=rec["live_apply_allowed"],
            cdp_port=int(rec["cdp_port"]),
        )

    def update_candidate(
        self,
        candidate_id: str,
        *,
        full_name: str | None = None,
        email: str | None = None,
        profile: dict[str, Any] | None = None,
        preferences: dict[str, Any] | None = None,
        answers: dict[str, str] | None = None,
        authorization: dict[str, Any] | None = None,
        status: str | None = None,
        authorization_status: str | None = None,
        live_apply_allowed: bool | None = None,
        daily_limit: int | None = None,
        force_reset: bool = False,
    ) -> dict[str, Any]:
        """Update candidate metadata and isolated workspace files atomically."""
        rec = self.get_candidate(candidate_id)
        cid = rec["candidate_id"]
        ctx = self.get_context(cid)
        ctx.ensure_directories()

        existing_auth = ctx.load_authorization()
        existing_auth_status = str(existing_auth.get("status") or "").strip().lower()
        currently_revoked = (
            str(rec.get("authorization_status") or "").strip().lower() == "revoked"
            or existing_auth_status == "revoked"
            or bool(str(existing_auth.get("revokedAt") or "").strip())
        )
        requested_auth_status = (
            str(authorization_status).strip().lower()
            if authorization_status is not None
            else (
                str(authorization.get("status")).strip().lower()
                if authorization is not None and authorization.get("status") is not None
                else None
            )
        )
        if currently_revoked and not force_reset and requested_auth_status in {"approved", "owner_attested"}:
            raise ValueError(
                f"Candidate {cid} authorization is revoked; refusing to overwrite with "
                f"{requested_auth_status!r} without force_reset=True."
            )

        if profile is not None:
            if "lastParsedResume" in profile:
                raise ValueError("Resume review state can only be changed through the review workflow.")
            merged_prof = ctx.load_profile()
            merged_prof.update(profile)
            merged_prof["candidateId"] = cid
            atomic_write_json(ctx.profile_path, merged_prof)
            if full_name is None and profile.get("fullName"):
                full_name = str(profile["fullName"]).strip()
            if email is None and profile.get("email"):
                email = str(profile["email"]).strip()

        if preferences is not None:
            merged_pref = ctx.load_preferences()
            merged_pref.update(preferences)
            atomic_write_json(ctx.preferences_path, merged_pref)

        if answers is not None:
            merged_ans = ctx.load_answers()
            merged_ans.update({str(k): "" if v is None else str(v) for k, v in answers.items()})
            atomic_write_json(ctx.answers_path, merged_ans)

        revoking = requested_auth_status == "revoked"
        if authorization is not None:
            merged_auth = dict(existing_auth)
            merged_auth.update(authorization)
            merged_auth["candidateId"] = cid
            merged_auth["updatedAt"] = _utc_now_iso()
            if revoking:
                merged_auth["status"] = "revoked"
                merged_auth["liveApplyAllowed"] = False
                merged_auth["ownerVerifiedLive"] = False
            atomic_write_json(ctx.authorization_path, merged_auth)
            if authorization_status is None and authorization.get("status"):
                authorization_status = str(authorization["status"]).strip().lower()
        elif revoking and ctx.authorization_path.exists():
            merged_auth = dict(existing_auth)
            merged_auth["candidateId"] = cid
            merged_auth["status"] = "revoked"
            merged_auth["liveApplyAllowed"] = False
            merged_auth["ownerVerifiedLive"] = False
            merged_auth["updatedAt"] = _utc_now_iso()
            atomic_write_json(ctx.authorization_path, merged_auth)

        if revoking:
            live_apply_allowed = False

        new_roles = (
            preferences.get("target_roles")
            if preferences and "target_roles" in preferences
            else rec.get("target_roles", [])
        )
        now = _utc_now_iso()
        new_status = status if status is not None else rec["status"]
        archived_at = now if new_status == "archived" else (None if new_status == "active" else rec["archived_at"])
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE candidates SET
                    full_name = ?,
                    email = ?,
                    status = ?,
                    authorization_status = ?,
                    live_apply_allowed = ?,
                    target_roles_json = ?,
                    daily_limit = ?,
                    updated_at = ?,
                    archived_at = ?
                WHERE candidate_id = ?
                """,
                (
                    full_name if full_name is not None else rec["full_name"],
                    email if email is not None else rec["email"],
                    new_status,
                    authorization_status if authorization_status is not None else rec["authorization_status"],
                    1 if (rec["live_apply_allowed"] if live_apply_allowed is None else live_apply_allowed) else 0,
                    json.dumps(new_roles),
                    int(daily_limit) if daily_limit is not None else int(rec["daily_limit"]),
                    now,
                    archived_at,
                    cid,
                ),
            )
            self._log_event(conn, cid, "updated", {"status": new_status})
            conn.commit()
        return self.get_candidate(cid)

    def upload_resume(self, candidate_id: str, src_path: Path | str, *, variant: str = "default") -> Path:
        """Validate and copy a PDF/DOCX resume safely into the candidate's isolated resumes dir."""
        ctx = self.get_context(candidate_id)
        ctx.ensure_directories()
        src = Path(src_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Resume file not found: {src_path}")
        ext = src.suffix.lower()
        if ext not in _ALLOWED_RESUME_EXTS:
            raise ValueError(f"Unsupported resume extension {ext!r}; allowed: {sorted(_ALLOWED_RESUME_EXTS)}")
        if not _RESUME_VARIANT_RE.match(variant):
            raise ValueError(f"Invalid resume variant name {variant!r}")
        dest = safe_resolve_under(ctx.resumes_dir, f"{variant}{ext}")
        shutil.copy2(src, dest)
        if os.name == "posix":
            try:
                os.chmod(dest, 0o600)
            except OSError:
                pass
        prof = ctx.load_profile()
        variants = dict(prof.get("resumeVariants") or {}) if isinstance(prof.get("resumeVariants"), dict) else {}
        if variant == "default":
            prof["resumePath"] = str(dest)
        else:
            variants[variant] = str(dest)
            prof["resumeVariants"] = variants
            if not prof.get("resumePath"):
                prof["resumePath"] = str(dest)
        atomic_write_json(ctx.profile_path, prof)
        return dest

    def upload_resume_bytes(
        self,
        candidate_id: str,
        filename: str,
        data: bytes,
        *,
        variant: str = "default",
    ) -> dict[str, Any]:
        """Validate, store, and extract unconfirmed profile facts from uploaded PDF/DOCX bytes."""
        from core.candidates.resume_parser import parse_resume_file

        if not data:
            raise ValueError("Empty resume file.")
        if len(data) > 10 * 1024 * 1024:
            raise ValueError("Resume exceeds 10 MB limit.")
        ext = Path(str(filename or "")).suffix.lower()
        if ext not in _ALLOWED_RESUME_EXTS:
            raise ValueError(f"Unsupported resume extension {ext!r}; allowed: {sorted(_ALLOWED_RESUME_EXTS)}")
        if not _RESUME_VARIANT_RE.match(variant):
            raise ValueError(f"Invalid resume variant name {variant!r}")
        ctx = self.get_context(candidate_id)
        ctx.ensure_directories()
        dest = safe_resolve_under(ctx.resumes_dir, f"{variant}{ext}")
        with tempfile.NamedTemporaryFile(prefix=".res_", suffix=ext, dir=str(ctx.resumes_dir), delete=False) as tf:
            tf.write(data)
            tmp_path = Path(tf.name)
        try:
            parsed = parse_resume_file(tmp_path)
            if os.name == "posix":
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
            os.replace(tmp_path, dest)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        prof = ctx.load_profile()
        variants = dict(prof.get("resumeVariants") or {}) if isinstance(prof.get("resumeVariants"), dict) else {}
        if variant == "default":
            prof["resumePath"] = str(dest)
        else:
            variants[variant] = str(dest)
            prof["resumeVariants"] = variants
            if not prof.get("resumePath"):
                prof["resumePath"] = str(dest)
        prof["lastParsedResume"] = {
            "file_name": dest.name,
            "variant": variant,
            "extracted": parsed["extracted"],
            "missing_fields": parsed["missing_fields"],
            "manual_review_required": parsed["manual_review_required"],
            "verified": False,
        }
        prof["lastParsedResume"]["reviewDigest"] = _resume_review_digest(ctx.candidate_id, dest, prof["lastParsedResume"])
        atomic_write_json(ctx.profile_path, prof)
        return {"path": str(dest), "variant": variant, "parsed": parsed}

    def review_resume_extraction(self, candidate_id: str, *, expected_digest: str, confirmed: bool) -> dict[str, Any]:
        """Record an explicit review of the current extraction; never approve answers."""
        if confirmed is not True:
            raise ValueError("Explicit review confirmation is required.")
        ctx = self.get_context(candidate_id)
        profile = ctx.load_profile()
        review = profile.get("lastParsedResume")
        if not isinstance(review, dict):
            raise ValueError("No extracted resume to review.")
        path = safe_resolve_under(ctx.resumes_dir, str(review.get("file_name") or ""))
        try:
            current = _resume_review_digest(ctx.candidate_id, path, review)
        except OSError as exc:
            raise ValueError("Resume is unavailable for review.") from exc
        if not expected_digest or current != expected_digest or current != review.get("reviewDigest"):
            raise ValueError("Resume or extracted information changed; review it again.")
        review["verified"] = True
        review["manual_review_required"] = False
        review["reviewedAt"] = _utc_now_iso()
        atomic_write_json(ctx.profile_path, profile)
        return review

    def restore_candidate(self, candidate_id: str) -> dict[str, Any]:
        """Restore an archived candidate back to paused state (never silently approves auth)."""
        ctx = self.get_context(candidate_id)
        if ctx.stop_file.exists():
            ctx.stop_file.unlink()
        return self.update_candidate(candidate_id, status="paused", authorization_status="pending", live_apply_allowed=False)

    def _schedule_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["enabled"] = bool(d.get("enabled"))
        try:
            d["allowed_platforms"] = json.loads(d.pop("allowed_platforms_json") or '["ats"]')
        except json.JSONDecodeError:
            d["allowed_platforms"] = ["ats"]
        try:
            d["working_days"] = json.loads(d.pop("working_days_json") or '["mon","tue","wed","thu","fri"]')
        except json.JSONDecodeError:
            d["working_days"] = ["mon", "tue", "wed", "thu", "fri"]
        try:
            d["last_result"] = json.loads(d.pop("last_result_json") or "{}")
        except json.JSONDecodeError:
            d["last_result"] = {}
        return d

    def get_schedule(self, candidate_id: str) -> dict[str, Any] | None:
        cid = validate_candidate_id(candidate_id)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM candidate_schedules WHERE candidate_id = ?", (cid,)).fetchone()
        return self._schedule_row_to_dict(row) if row else None

    def upsert_schedule(
        self,
        candidate_id: str,
        *,
        enabled: bool = True,
        allowed_platforms: list[str] | None = None,
        working_days: list[str] | None = None,
        start_hour: int = 9,
        end_hour: int = 18,
        timezone_name: str = "UTC",
        daily_limit: int = 25,
        weekly_limit: int = 100,
        mode: str = "dry_run",
    ) -> dict[str, Any]:
        cid = validate_candidate_id(candidate_id)
        self.get_candidate(cid)
        platforms = [str(p).strip().lower() for p in (allowed_platforms or ["ats"]) if str(p).strip()] or ["ats"]
        days = [str(d).strip().lower()[:3] for d in (working_days or ["mon", "tue", "wed", "thu", "fri"]) if str(d).strip()]
        clean_mode = "live" if str(mode or "").strip().lower() == "live" else "dry_run"
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO candidate_schedules (
                    candidate_id, enabled, allowed_platforms_json, working_days_json,
                    start_hour, end_hour, timezone, daily_limit, weekly_limit, mode, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    allowed_platforms_json = excluded.allowed_platforms_json,
                    working_days_json = excluded.working_days_json,
                    start_hour = excluded.start_hour,
                    end_hour = excluded.end_hour,
                    timezone = excluded.timezone,
                    daily_limit = excluded.daily_limit,
                    weekly_limit = excluded.weekly_limit,
                    mode = excluded.mode,
                    updated_at = excluded.updated_at
                """,
                (
                    cid,
                    1 if enabled else 0,
                    json.dumps(platforms),
                    json.dumps(days),
                    max(0, min(23, int(start_hour))),
                    max(0, min(23, int(end_hour))),
                    str(timezone_name or "UTC").strip(),
                    max(0, int(daily_limit)),   # 0 = unlimited
                    max(0, int(weekly_limit)),  # 0 = unlimited
                    clean_mode,
                    now,
                ),
            )
            self._log_event(conn, cid, "schedule_updated", {"enabled": enabled, "mode": clean_mode})
        out = self.get_schedule(cid)
        assert out is not None
        return out

    def delete_schedule(self, candidate_id: str) -> None:
        cid = validate_candidate_id(candidate_id)
        with self._connect() as conn:
            conn.execute("DELETE FROM candidate_schedules WHERE candidate_id = ?", (cid,))

    def list_schedules(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if enabled_only:
                rows = conn.execute("SELECT * FROM candidate_schedules WHERE enabled = 1 ORDER BY candidate_id ASC").fetchall()
            else:
                rows = conn.execute("SELECT * FROM candidate_schedules ORDER BY candidate_id ASC").fetchall()
        return [self._schedule_row_to_dict(r) for r in rows]

    def mark_schedule_ran(self, candidate_id: str, *, result_json: str = "{}") -> None:
        cid = validate_candidate_id(candidate_id)
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE candidate_schedules SET last_run_at = ?, last_result_json = ?, updated_at = ? WHERE candidate_id = ?",
                (now, result_json, now, cid),
            )

    def pause_candidate(self, candidate_id: str) -> dict[str, Any]:
        return self.update_candidate(candidate_id, status="paused")

    def resume_candidate(self, candidate_id: str) -> dict[str, Any]:
        ctx = self.get_context(candidate_id)
        if ctx.stop_file.exists():
            ctx.stop_file.unlink()
        return self.update_candidate(candidate_id, status="active")

    def stop_candidate(self, candidate_id: str) -> dict[str, Any]:
        ctx = self.get_context(candidate_id)
        ctx.ensure_directories()
        atomic_write_text(ctx.stop_file, f"stopped at {_utc_now_iso()}\n")
        return self.update_candidate(candidate_id, status="paused")

    def unstop_candidate(self, candidate_id: str) -> dict[str, Any]:
        ctx = self.get_context(candidate_id)
        if ctx.stop_file.exists():
            ctx.stop_file.unlink()
        return self.update_candidate(candidate_id, status="active")

    def archive_candidate(self, candidate_id: str) -> dict[str, Any]:
        ctx = self.get_context(candidate_id)
        if not ctx.stop_file.exists():
            ctx.ensure_directories()
            atomic_write_text(ctx.stop_file, f"archived at {_utc_now_iso()}\n")
        return self.update_candidate(candidate_id, status="archived", authorization_status="archived")

    def delete_candidate(self, candidate_id: str, *, confirm: bool = False) -> None:
        """Permanently delete a candidate record and isolated workspace (requires confirm=True)."""
        if not confirm:
            raise ValueError("Refusing to delete candidate without confirm=True.")
        cid = validate_candidate_id(candidate_id)
        rec = self.get_candidate(cid)
        ws = Path(rec["workspace_path"]).resolve()
        ws.relative_to(self.candidates_dir.resolve())
        with self._connect() as conn:
            conn.execute("DELETE FROM candidates WHERE candidate_id = ?", (cid,))
            conn.commit()
        if ws.exists():
            shutil.rmtree(ws)

    def export_candidate(self, candidate_id: str, dest_dir: Path | str | None = None) -> Path:
        """Create a zip archive containing the candidate's isolated workspace data."""
        cid = validate_candidate_id(candidate_id)
        ctx = self.get_context(cid)
        out_dir = Path(dest_dir).resolve() if dest_dir else self.backups_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        archive_base = out_dir / f"{cid.lower()}-export-{stamp}"
        zip_path = Path(shutil.make_archive(str(archive_base), "zip", root_dir=str(ctx.workspace_dir)))
        if os.name == "posix":
            try:
                os.chmod(zip_path, 0o600)
            except OSError:
                pass
        return zip_path

    def readiness_summary(self, candidate_id: str) -> dict[str, Any]:
        """Compute factual readiness and ledger metrics for one candidate."""
        rec = self.get_candidate(candidate_id)
        ctx = self.get_context(candidate_id)
        prof = ctx.load_profile()
        answers = ctx.load_answers()
        resumes = [p for p in ctx.resumes_dir.rglob("*") if p.is_file() and p.suffix.lower() in _ALLOWED_RESUME_EXTS]
        if ctx.default_resume_path.is_file() and ctx.default_resume_path not in resumes:
            resumes.append(ctx.default_resume_path)
        explicit_rp = str(prof.get("resumePath") or "").strip()
        if explicit_rp and Path(explicit_rp).is_file() and Path(explicit_rp) not in resumes:
            resumes.append(Path(explicit_rp))

        missing: list[str] = []
        for key in ("fullName", "email", "country", "yearsOfExperience"):
            if not str(prof.get(key) or "").strip():
                missing.append(key)
        if not resumes:
            missing.append("resume")

        auth = ctx.load_authorization()
        auth_mode = str(auth.get("authorizationMode") or "").strip().lower()
        if not auth_mode:
            auth_mode = "owner_default" if (ctx.is_owner and not ctx.authorization_path.exists()) else "unspecified"
        consent = auth.get("candidateConsent")
        candidate_signed_conf = (
            isinstance(consent, dict) and consent.get("candidateSignedConfirmation") is True
        )
        candidate_signature_on_file = auth_mode == "candidate_signed" or candidate_signed_conf

        auth_ok, auth_reason = ctx.authorization_is_valid()
        live_ok, live_reason = ctx.can_submit(send=True)
        submitted = 0
        unknown = 0
        total_events = 0
        skipped = 0
        failed = 0
        if ctx.csv_path.is_file():
            with ctx.csv_path.open("r", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    total_events += 1
                    st = (row.get("status") or "").strip().lower()
                    if st == "submitted":
                        submitted += 1
                    elif st == "submission_unknown":
                        unknown += 1
                    elif st == "skipped":
                        skipped += 1
                    elif st == "failed":
                        failed += 1

        checks_passed = 0
        if str(prof.get("fullName") or "").strip() and str(prof.get("email") or "").strip():
            checks_passed += 1
        if str(prof.get("country") or "").strip() and str(prof.get("yearsOfExperience") or "").strip():
            checks_passed += 1
        if resumes:
            checks_passed += 1
        if len([v for v in answers.values() if str(v).strip()]) > 0:
            checks_passed += 1
        if auth_ok:
            checks_passed += 1

        return {
            "candidate_id": ctx.candidate_id,
            "full_name": rec["full_name"],
            "email": rec["email"],
            "status": rec["status"],
            "is_owner": rec["is_owner"],
            "cdp_port": ctx.cdp_port,
            "stopped": ctx.is_stopped(self.repo_root),
            "authorization_status": rec["authorization_status"],
            "authorization_valid": auth_ok,
            "authorization_reason": auth_reason,
            "authorization_mode": auth_mode,
            "candidate_signature_on_file": candidate_signature_on_file,
            "live_apply_allowed": rec["live_apply_allowed"],
            "execution_mode": "live_capable" if live_ok else "dry_run_only",
            "live_block_reason": None if live_ok else live_reason,
            "profile_complete": len(missing) == 0,
            "missing_fields": missing,
            "resume_count": len(resumes),
            "answer_rules_count": len([v for v in answers.values() if str(v).strip()]),
            "readiness_pct": int(round((checks_passed / 5.0) * 100)),
            "submitted_count": submitted,
            "unknown_count": unknown,
            "total_events": total_events,
            "skipped_count": skipped,
            "failed_count": failed,
            "daily_limit": rec["daily_limit"],
            "target_roles": rec["target_roles"],
        }

    def record_shared_job(self, job: dict[str, Any]) -> None:
        """Upsert a public discovered listing into shared_jobs (no candidate PII)."""
        job_key = str(job.get("job_key") or job.get("url") or "").strip()
        if not job_key:
            raise ValueError("shared_job requires job_key or url")
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO shared_jobs (
                    job_key, source_platform, url, employer, employer_domain, title,
                    location, remote_eligible, ats_provider, requisition_id, career_url,
                    discovered_at, last_verified_at, expired
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_key) DO UPDATE SET
                    last_verified_at = excluded.last_verified_at,
                    expired = excluded.expired,
                    career_url = CASE WHEN excluded.career_url != '' THEN excluded.career_url ELSE shared_jobs.career_url END
                """,
                (
                    job_key,
                    str(job.get("source_platform") or ""),
                    str(job.get("url") or ""),
                    str(job.get("employer") or ""),
                    str(job.get("employer_domain") or ""),
                    str(job.get("title") or ""),
                    str(job.get("location") or ""),
                    1 if job.get("remote_eligible") else 0,
                    str(job.get("ats_provider") or ""),
                    str(job.get("requisition_id") or ""),
                    str(job.get("career_url") or ""),
                    str(job.get("discovered_at") or now),
                    now,
                    1 if job.get("expired") else 0,
                ),
            )
            conn.commit()

    def list_shared_jobs(self, *, source_platform: str = "", include_expired: bool = False, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if not include_expired and source_platform:
                rows = conn.execute(
                    "SELECT * FROM shared_jobs WHERE expired = 0 AND source_platform = ? ORDER BY discovered_at DESC LIMIT ?",
                    (source_platform, limit),
                ).fetchall()
            elif not include_expired:
                rows = conn.execute(
                    "SELECT * FROM shared_jobs WHERE expired = 0 ORDER BY discovered_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            elif source_platform:
                rows = conn.execute(
                    "SELECT * FROM shared_jobs WHERE source_platform = ? ORDER BY discovered_at DESC LIMIT ?",
                    (source_platform, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM shared_jobs ORDER BY discovered_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["remote_eligible"] = bool(item["remote_eligible"])
            item["expired"] = bool(item["expired"])
            out.append(item)
        return out


def resolve_candidate_context(
    candidate_id: str | None = None,
    *,
    repo_root: Path | str = ".",
    data_dir: Path | str | None = None,
    cdp_port: int | None = None,
) -> CandidateContext:
    """Resolve an explicit CandidateContext from the registry, or fallback to legacy MK-0001."""
    root = Path(repo_root).resolve()
    cid = validate_candidate_id(candidate_id or OWNER_CANDIDATE_ID)
    ddir = Path(data_dir).resolve() if data_dir else default_data_dir(root)
    db_file = ddir / "registry.sqlite"
    if db_file.is_file():
        reg = CandidateRegistry(data_dir=ddir, repo_root=root)
        try:
            ctx = reg.get_context(cid)
            if cdp_port is not None:
                from dataclasses import replace

                ctx = replace(ctx, cdp_port=int(cdp_port))
            return ctx
        except KeyError:
            if cid != OWNER_CANDIDATE_ID:
                raise
    if cid != OWNER_CANDIDATE_ID:
        raise KeyError(f"Candidate {cid} is not registered in {db_file}.")
    return CandidateContext.for_legacy_owner(root, cdp_port=cdp_port or 9222)
