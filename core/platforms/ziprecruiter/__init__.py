"""ZipRecruiter isolated platform driver (Split-pane 1-Click Apply + Cloudflare halt)."""

from core.platforms.ziprecruiter.driver import (
    _close_any_modal,
    _fill_container_questions,
    _job_dedupe_key,
    _match_profile,
    apply_from_search_pages,
    apply_to_job,
    build_search_url,
    extract_job_id_from_url,
    is_cloudflare_challenge,
    search_jobs,
)

__all__ = [
    "_close_any_modal",
    "_fill_container_questions",
    "_job_dedupe_key",
    "_match_profile",
    "apply_from_search_pages",
    "apply_to_job",
    "build_search_url",
    "extract_job_id_from_url",
    "is_cloudflare_challenge",
    "search_jobs",
]
