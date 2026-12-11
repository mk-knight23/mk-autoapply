"""Resume variant selection helper mapped cleanly to resumes/{ai,client,support}/."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_CLIENT_RE = re.compile(
    r"\b(client|solution\w*|forward[- ]deployed|consulting|consultant|presales|sales engineer|account)\b",
    re.I,
)
_SUPPORT_RE = re.compile(
    r"\b(support|helpdesk|service desk|qa|quality assurance|operations|technician)\b",
    re.I,
)


def select_resume_for_job(title: str, profile: dict[str, Any] | None = None) -> str:
    """Choose the best existing resume PDF path from profile['resumeVariants'] for a job title."""
    prof = profile or {}
    variants = prof.get("resumeVariants") or {}
    default_path = str(prof.get("resumePath") or prof.get("resume_path") or "./resume.pdf").strip()

    chosen = ""
    if isinstance(variants, dict):
        if _CLIENT_RE.search(title or ""):
            chosen = str(variants.get("client") or "").strip()
        elif _SUPPORT_RE.search(title or ""):
            chosen = str(variants.get("support") or "").strip()
        if not chosen:
            chosen = str(variants.get("ai") or "").strip()

    for candidate in (chosen, default_path, "./resume.pdf"):
        if candidate and Path(candidate).exists():
            return str(Path(candidate).resolve())
    return default_path
