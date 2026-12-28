"""Multi-candidate context, isolated workspace paths, SQLite registry, and owner migration."""

from core.candidates.context import (
    OWNER_CANDIDATE_ID,
    CandidateContext,
    safe_resolve_under,
    validate_candidate_id,
)
from core.candidates.discovery_store import (
    compute_shared_job_key,
    distribute_shared_jobs,
    ingest_shared_jobs,
    matches_candidate_preferences,
    normalize_public_job_url,
)
from core.candidates.migration import migrate_owner_to_mk0001, preview_owner_migration, rollback_owner_migration
from core.candidates.resume_parser import parse_resume_file
from core.candidates.scheduler import evaluate_schedule_eligibility, run_scheduler_tick
from core.candidates.storage import CandidateRegistry, default_data_dir, resolve_candidate_context

__all__ = [
    "OWNER_CANDIDATE_ID",
    "CandidateContext",
    "CandidateRegistry",
    "compute_shared_job_key",
    "default_data_dir",
    "distribute_shared_jobs",
    "evaluate_schedule_eligibility",
    "ingest_shared_jobs",
    "matches_candidate_preferences",
    "migrate_owner_to_mk0001",
    "normalize_public_job_url",
    "parse_resume_file",
    "preview_owner_migration",
    "resolve_candidate_context",
    "rollback_owner_migration",
    "run_scheduler_tick",
    "safe_resolve_under",
    "validate_candidate_id",
]
from core.candidates.allowlist import is_candidate_allowed, load_allowlist  # noqa: F401
