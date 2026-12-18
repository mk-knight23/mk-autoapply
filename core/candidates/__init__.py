"""Multi-candidate context, isolated workspace paths, SQLite registry, and owner migration."""

from core.candidates.context import (
    OWNER_CANDIDATE_ID,
    CandidateContext,
    safe_resolve_under,
    validate_candidate_id,
)
from core.candidates.migration import migrate_owner_to_mk0001, rollback_owner_migration
from core.candidates.storage import CandidateRegistry, default_data_dir, resolve_candidate_context

__all__ = [
    "OWNER_CANDIDATE_ID",
    "CandidateContext",
    "CandidateRegistry",
    "default_data_dir",
    "migrate_owner_to_mk0001",
    "resolve_candidate_context",
    "rollback_owner_migration",
    "safe_resolve_under",
    "validate_candidate_id",
]
