"""Platform profile subsystem: build, verify and populate candidate profiles before applying."""

from __future__ import annotations

from core.profile.adapters import (
    ALIASES,
    NOT_APPLICABLE,
    PROFILE_PLATFORMS,
    get_adapter,
    list_platforms,
)
from core.profile.base import ProfileAdapter, ProfileStatus
from core.profile.payload import build_payload, fingerprint, resolve_resume

__all__ = [
    "ALIASES",
    "NOT_APPLICABLE",
    "PROFILE_PLATFORMS",
    "ProfileAdapter",
    "ProfileStatus",
    "build_payload",
    "fingerprint",
    "get_adapter",
    "list_platforms",
    "resolve_resume",
]
