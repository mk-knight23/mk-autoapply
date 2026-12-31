"""Canonical candidate-profile payload shared by every platform profile adapter.

Every platform (ZipRecruiter, Wellfound, Indeed, MyGreenhouse, ...) asks for the same
facts in slightly different shapes. ``build_payload`` turns ``profile.json`` + the
curated answer bank into one dictionary the adapters read from, so a new platform
profile adapter only has to map field names, not re-derive candidate facts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _s(value: Any) -> str:
    return str(value or "").strip()


def _is_legacy_owner(profile: dict[str, Any]) -> bool:
    cid = _s(profile.get("candidateId")).upper()
    if profile.get("isOwner") is False:
        return False
    if profile.get("isOwner") is True:
        return not cid or cid == "MK-0001"
    return (not cid or cid == "MK-0001") and not _s(profile.get("resumesDir"))


def default_skills(profile: dict[str, Any], answers: dict[str, str] | None = None) -> list[str]:
    """Return a deduplicated skill list from profile.skills or the bank's language answers."""
    raw = profile.get("skills")
    skills: list[str] = []
    if isinstance(raw, list):
        skills = [str(x).strip() for x in raw if str(x).strip()]
    elif isinstance(raw, str):
        skills = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]

    if not skills:
        # Derive from the answer bank's programming-languages answer (already curated).
        for q, a in (answers or {}).items():
            ql = q.lower()
            if "programming language" in ql or ql.strip() in {"skills", "technical skills"}:
                for part in str(a or "").replace(";", ",").split(","):
                    name = part.split("(")[0].strip()
                    if name and len(name) <= 40:
                        skills.append(name)

    if not skills and _is_legacy_owner(profile):
        skills = ["Python", "TypeScript", "JavaScript", "SQL", "FastAPI", "LangGraph", "RAG", "Docker"]

    seen: set[str] = set()
    out: list[str] = []
    for s in skills:
        key = s.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(s)
    return out


def build_payload(profile: dict[str, Any] | None, answers: dict[str, str] | None = None) -> dict[str, Any]:
    """Build the canonical profile payload used by every platform adapter."""
    profile = profile or {}
    cid = _s(profile.get("candidateId")).upper()
    is_legacy_owner = _is_legacy_owner(profile)
    first = _s(profile.get("firstName"))
    last = _s(profile.get("lastName"))
    full = _s(profile.get("fullName")) or " ".join(p for p in (first, last) if p)
    headline = _s(profile.get("headline"))
    city = _s(profile.get("city"))
    country = _s(profile.get("country")) or ("India" if is_legacy_owner else "")
    years = _s(profile.get("yearsOfExperience"))

    # Location facts: prefer explicit fields, otherwise compose from city/country.
    location = _s(profile.get("location"))
    if not location:
        location = _s(profile.get("address")) or (
            f"{city}, {country}" if city and country and city.lower() != "remote" else (country or city)
        )

    bio = _s(profile.get("bio")) or _s(profile.get("summary"))
    if not bio:
        if headline:
            bio = f"{headline} with {years + ' years of ' if years else ''}experience delivering production software systems."
        elif is_legacy_owner:
            bio = (
                f"Applied AI & Full-Stack Engineer with {years + ' years' if years else 'hands-on'} "
                f"experience building LLM applications, agentic workflows and production web systems."
            )

    skills_list = default_skills(profile, answers)
    portfolio_url = _s(profile.get("portfolio") or profile.get("website"))
    what_ive_built = _s(profile.get("whatIveBuilt"))
    if not what_ive_built and (skills_list or portfolio_url):
        parts = []
        if skills_list:
            parts.append(f"Built systems with {', '.join(skills_list[:6])}")
        if portfolio_url:
            parts.append(f"portfolio {portfolio_url}")
        what_ive_built = "; ".join(parts) + "."

    work_pref = _s(profile.get("workPreference")).lower()
    if "remoteOk" in profile:
        remote_ok = bool(profile.get("remoteOk"))
    elif is_legacy_owner:
        remote_ok = True
    else:
        remote_ok = "remote" in work_pref

    if "willingToRelocate" in profile:
        relocate_ok = bool(profile.get("willingToRelocate"))
    elif "relocateOk" in profile:
        relocate_ok = bool(profile.get("relocateOk"))
    elif is_legacy_owner:
        relocate_ok = True
    else:
        relocate_ok = False

    resumes_dir = _s(profile.get("resumesDir"))
    default_resume = _s(profile.get("resumePath"))
    if not default_resume and resumes_dir:
        default_resume = str(Path(resumes_dir) / "default.pdf")
    elif not default_resume and is_legacy_owner:
        default_resume = "./resume.pdf"

    return {
        "candidate_id": cid or ("MK-0001" if is_legacy_owner else ""),
        "first_name": first,
        "last_name": last,
        "full_name": full,
        "email": _s(profile.get("email")),
        "phone": _s(profile.get("phone")),
        "headline": headline,
        "bio": bio,
        "what_ive_built": what_ive_built,
        "city": city,
        "country": country,
        "location": location,
        "preferred_location": _s(profile.get("preferredLocation")) or city or location,
        "remote_ok": remote_ok,
        "relocate_ok": relocate_ok,
        "website": portfolio_url,
        "linkedin": _s(profile.get("linkedin")),
        "github": _s(profile.get("github")),
        "twitter": _s(profile.get("twitter")),
        "years_experience": years,
        "roles": [str(r) for r in (profile.get("targetRoles") or profile.get("roles") or []) if str(r).strip()],
        "skills": skills_list,
        "degree": _s(profile.get("degree")),
        "college": _s(profile.get("college")),
        "graduation_year": _s(profile.get("graduationYear")),
        "resume_path": default_resume,
        "raw_profile": dict(profile),
    }


def resolve_resume(payload: dict[str, Any], profile: dict[str, Any] | None = None) -> str:
    """Return an existing resume file path without falling back to another candidate's file."""
    from core.common.resumes import select_resume_for_job

    profile = profile if profile is not None else (payload.get("raw_profile") or {})
    is_legacy_owner = _is_legacy_owner(profile) and not _s(payload.get("candidate_id") or "") or (
        _s(profile.get("candidateId") or payload.get("candidate_id")).upper() == "MK-0001"
        and _is_legacy_owner(profile)
    )
    try:
        variant = select_resume_for_job("AI Engineer", profile)
    except Exception:
        variant = ""
    candidates = [payload.get("resume_path"), variant]
    if is_legacy_owner:
        candidates.append("./resume.pdf")
    for cand in candidates:
        if cand and Path(str(cand)).is_file():
            return str(Path(str(cand)).resolve())
    return str(payload.get("resume_path") or "")


_FINGERPRINT_KEYS = (
    "full_name", "email", "phone", "headline", "bio", "what_ive_built", "location",
    "preferred_location", "remote_ok", "relocate_ok", "website", "linkedin", "github",
    "twitter", "years_experience", "skills", "degree", "college", "graduation_year",
)


def fingerprint(payload: dict[str, Any]) -> str:
    """Stable hash of the canonical facts pushed to platform profiles.

    If this changes, the next profile pass upgrades every platform profile so newly
    added facts (a new link, skill, bio, phone…) are pushed everywhere.
    """
    blob = json.dumps({k: (payload or {}).get(k) for k in _FINGERPRINT_KEYS}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
