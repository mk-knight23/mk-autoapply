"""Dice Remote Easy Apply platform package."""

from core.platforms.dice.driver import (
    apply_to_job,
    build_search_url,
    extract_job_cards,
    extract_job_id_from_url,
    is_blocked,
    is_logged_in,
)

__all__ = [
    "apply_to_job",
    "build_search_url",
    "extract_job_cards",
    "extract_job_id_from_url",
    "is_blocked",
    "is_logged_in",
]
