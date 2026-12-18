"""Resume variant selection helper mapped cleanly per candidate workspace."""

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
    """Choose the best existing resume path from profile without leaking another candidate's resume."""
    prof = profile or {}
    variants = prof.get("resumeVariants") or {}
    default_path = str(prof.get("resumePath") or prof.get("resume_path") or "").strip()
    cid = str(prof.get("candidateId") or "").strip().upper()
    resumes_dir = str(prof.get("resumesDir") or "").strip()
    is_legacy_owner = (not cid or cid == "MK-0001") and not resumes_dir

    chosen = ""
    if isinstance(variants, dict):
        if _CLIENT_RE.search(title or ""):
            chosen = str(variants.get("client") or "").strip()
        elif _SUPPORT_RE.search(title or ""):
            chosen = str(variants.get("support") or "").strip()
        if not chosen:
            chosen = str(variants.get("ai") or variants.get("default") or "").strip()

    candidates: list[str] = [chosen, default_path]
    if resumes_dir:
        for ext in (".pdf", ".docx"):
            candidates.append(str(Path(resumes_dir) / f"default{ext}"))
    if is_legacy_owner:
        candidates.append("./resume.pdf")

    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return default_path
