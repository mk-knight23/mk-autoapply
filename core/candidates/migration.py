"""Reversible, idempotent migration of the existing owner workspace to MK-0001."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from core.candidates.context import OWNER_CANDIDATE_ID, CandidateContext
from core.candidates.storage import CandidateRegistry, atomic_write_json, default_data_dir


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _count_csv_rows(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open("r", encoding="utf-8", newline="") as handle:
        return sum(1 for _ in csv.DictReader(handle))


def _workspace_checksums(workspace: Path) -> dict[str, str]:
    return {
        str(p.relative_to(workspace)): _sha256_file(p)
        for p in sorted(workspace.rglob("*"))
        if p.is_file() and p != workspace / "migration_manifest.json"
    }


def _copy_dir_contents(src: Path, dst: Path) -> int:
    if not src.is_dir():
        return 0
    copied = 0
    for item in sorted(src.rglob("*")):
        if not item.is_file() or item.name in {".gitkeep", ".DS_Store"}:
            continue
        rel = item.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        if os.name == "posix":
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        copied += 1
    return copied


def migrate_owner_to_mk0001(
    repo_root: Path | str = ".",
    *,
    data_dir: Path | str | None = None,
    cdp_port: int = 9222,
    force: bool = False,
) -> dict[str, Any]:
    """Migrate existing owner state into isolated MK-0001 workspace while keeping originals intact."""
    root = Path(repo_root).resolve()
    ddir = Path(data_dir).resolve() if data_dir else default_data_dir(root)
    lock_file = root / ".ats_run.lock"
    if lock_file.exists():
        raise RuntimeError(f"Active runner lock detected at {lock_file}; stop runners before migration.")

    # Validate source JSON/YAML/CSV files before creating backup or writing migration artifacts.
    profile: dict[str, Any] = {}
    if (root / "profile.json").is_file():
        profile = json.loads((root / "profile.json").read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            raise ValueError("Source profile.json must be a JSON object.")

    answers: dict[str, str] = {}
    if (root / "answers.json").is_file():
        raw_ans = json.loads((root / "answers.json").read_text(encoding="utf-8"))
        if not isinstance(raw_ans, dict):
            raise ValueError("Source answers.json must be a JSON object.")
        answers = {str(k): "" if v is None else str(v) for k, v in raw_ans.items()}

    preferences: dict[str, Any] = {}
    if (root / "config.yaml").is_file():
        preferences = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8")) or {}

    queue_state: dict[str, Any] = {}
    if (root / "queue_state.json").is_file():
        queue_state = json.loads((root / "queue_state.json").read_text(encoding="utf-8")) or {}

    src_csv = root / "applications.csv"
    src_csv_rows = _count_csv_rows(src_csv)
    full_name = str(profile.get("fullName") or "").strip() or "Owner (MK-0001)"
    email = str(profile.get("email") or "").strip()

    reg = CandidateRegistry(data_dir=ddir, repo_root=root)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = reg.backups_dir / f"mk0001-pre-migration-{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for rel in ("profile.json", "answers.json", "applications.csv", "queue_state.json", "config.yaml", "resume.pdf"):
        src_file = root / rel
        if src_file.is_file():
            shutil.copy2(src_file, backup_dir / rel)

    try:
        reg.get_candidate(OWNER_CANDIDATE_ID)
        exists = True
    except KeyError:
        exists = False

    if exists and force:
        raise RuntimeError("Forced owner migration is disabled: existing destination cannot be restored safely.")
    if exists and not (reg.workspace_for(OWNER_CANDIDATE_ID) / "migration_manifest.json").is_file():
        raise RuntimeError("Existing owner workspace has no migration manifest; inspect it before retrying.")

    if exists and not force:
        ctx = reg.get_context(OWNER_CANDIDATE_ID)
        return {
            "status": "already_migrated",
            "candidate_id": OWNER_CANDIDATE_ID,
            "workspace_dir": str(ctx.workspace_dir),
            "backup_dir": str(backup_dir),
            "originals_preserved": True,
        }

    if exists and force:
        ws = reg.workspace_for(OWNER_CANDIDATE_ID)
        ctx = CandidateContext.from_workspace(
            OWNER_CANDIDATE_ID,
            ws,
            is_owner=True,
            display_name=full_name,
            authorization_status="approved",
            live_apply_allowed=True,
            cdp_port=cdp_port,
        )
        reg.update_candidate(
            OWNER_CANDIDATE_ID,
            full_name=full_name,
            email=email,
            profile=profile,
            preferences=preferences,
            answers=answers,
            authorization={"status": "approved", "liveApplyAllowed": True, "source": "owner_migration"},
            status="active",
            authorization_status="approved",
            live_apply_allowed=True,
        )
    else:
        reg.create_candidate(
            candidate_id=OWNER_CANDIDATE_ID,
            full_name=full_name,
            email=email,
            profile=profile,
            preferences=preferences,
            answers=answers,
            authorization={"status": "approved", "liveApplyAllowed": True, "source": "owner_migration"},
            is_owner=True,
            live_apply_allowed=True,
            cdp_port=cdp_port,
        )
        ctx = reg.get_context(OWNER_CANDIDATE_ID)

    ctx.ensure_directories()
    if queue_state:
        atomic_write_json(ctx.queue_state_path, queue_state)
    if src_csv.is_file():
        shutil.copy2(src_csv, ctx.csv_path)
    if (root / "resume.pdf").is_file():
        shutil.copy2(root / "resume.pdf", ctx.default_resume_path)
    resumes_copied = _copy_dir_contents(root / "resumes", ctx.resumes_dir)
    queues_copied = _copy_dir_contents(root / "queue", ctx.queues_dir)
    claims_copied = _copy_dir_contents(root / "logs" / "company_claims", ctx.claims_dir)
    evidence_copied = _copy_dir_contents(root / "logs" / "evidence", ctx.evidence_dir)
    cover_letters_copied = _copy_dir_contents(root / "logs" / "cover_letters", ctx.cover_letters_dir)
    if (root / "logs" / "unknown_questions.json").is_file():
        shutil.copy2(root / "logs" / "unknown_questions.json", ctx.unknown_questions_path)
    if (root / "logs" / "profile_status.json").is_file():
        shutil.copy2(root / "logs" / "profile_status.json", ctx.logs_dir / "profile_status.json")
    if (root / "logs" / "career_cache.json").is_file():
        shutil.copy2(root / "logs" / "career_cache.json", ctx.logs_dir / "career_cache.json")

    dst_csv_rows = _count_csv_rows(ctx.csv_path)
    if dst_csv_rows != src_csv_rows:
        raise RuntimeError(f"Migration verification failed: src CSV rows={src_csv_rows}, migrated={dst_csv_rows}")
    if src_csv.is_file() and _sha256_file(src_csv) != _sha256_file(ctx.csv_path):
        raise RuntimeError("Migration verification failed: application ledger checksum mismatch")

    manifest = {
        "candidate_id": OWNER_CANDIDATE_ID,
        "migrated_at": datetime.now(timezone.utc).isoformat(),
        "repo_root": str(root),
        "data_dir": str(ddir),
        "workspace_dir": str(ctx.workspace_dir),
        "backup_dir": str(backup_dir),
        "originals_preserved": True,
        "workspace_checksums": _workspace_checksums(ctx.workspace_dir),
        "counts": {
            "csv_rows": dst_csv_rows,
            "answers": len(answers),
            "resumes_dir_files": resumes_copied,
            "queues_files": queues_copied,
            "claims_files": claims_copied,
            "evidence_files": evidence_copied,
            "cover_letters_files": cover_letters_copied,
            "profile_status_migrated": (ctx.logs_dir / "profile_status.json").is_file(),
        },
        "checksums": {
            "applications.csv": _sha256_file(ctx.csv_path) if ctx.csv_path.is_file() else "",
            "profile.json": _sha256_file(ctx.profile_path) if ctx.profile_path.is_file() else "",
            "answers.json": _sha256_file(ctx.answers_path) if ctx.answers_path.is_file() else "",
        },
    }
    manifest_path = ctx.workspace_dir / "migration_manifest.json"
    atomic_write_json(manifest_path, manifest)
    return {"status": "migrated", **manifest, "manifest_path": str(manifest_path)}


def preview_owner_migration(repo_root: Path | str = ".", *, data_dir: Path | str | None = None) -> dict[str, Any]:
    """Inspect source owner artifacts and counts without modifying any files."""
    root = Path(repo_root).resolve()
    ddir = Path(data_dir).resolve() if data_dir else default_data_dir(root)
    return {
        "candidate_id": OWNER_CANDIDATE_ID,
        "repo_root": str(root),
        "target_data_dir": str(ddir),
        "has_profile": (root / "profile.json").is_file(),
        "has_answers": (root / "answers.json").is_file(),
        "has_config": (root / "config.yaml").is_file(),
        "has_resume": (root / "resume.pdf").is_file(),
        "has_profile_status": (root / "logs" / "profile_status.json").is_file(),
        "csv_rows": _count_csv_rows(root / "applications.csv"),
        "active_lock": (root / ".ats_run.lock").exists(),
    }


def rollback_owner_migration(manifest_path: Path | str) -> dict[str, Any]:
    """Safely remove migrated MK-0001 workspace & registry entry while keeping backup + originals."""
    mpath = Path(manifest_path).resolve()
    if not mpath.is_file():
        raise FileNotFoundError(f"Migration manifest not found: {manifest_path}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    ddir = Path(manifest["data_dir"]).resolve()
    cid = str(manifest.get("candidate_id") or OWNER_CANDIDATE_ID)
    workspace = ddir / "candidates" / cid
    if cid != OWNER_CANDIDATE_ID or mpath != (workspace / "migration_manifest.json").resolve():
        raise RuntimeError("Unexpected migration manifest location or candidate ID")
    expected = manifest.get("workspace_checksums")
    if not isinstance(expected, dict) or _workspace_checksums(workspace) != expected:
        raise RuntimeError("Migration workspace changed or lacks integrity information; refusing rollback")
    reg = CandidateRegistry(data_dir=ddir, repo_root=Path(manifest.get("repo_root") or "."))
    try:
        reg.delete_candidate(cid, confirm=True)
    except KeyError:
        pass
    return {
        "status": "rolled_back",
        "candidate_id": cid,
        "backup_preserved": manifest.get("backup_dir"),
        "originals_preserved": True,
    }
