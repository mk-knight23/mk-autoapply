"""Isolated MyGreenhouse candidate portal (my.greenhouse.io) automation package."""

from core.platforms.mygreenhouse.driver import (
    apply_to_job,
    build_search_url,
    extract_job_cards,
    extract_job_id_from_url,
    is_blocked,
    is_logged_in,
    setup_profile,
)

__all__ = [
    "apply_to_job",
    "build_search_url",
    "extract_job_cards",
    "extract_job_id_from_url",
    "is_blocked",
    "is_logged_in",
    "setup_profile",
]
