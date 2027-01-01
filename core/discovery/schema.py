"""Canonical public job schema shared by every MK AutoApply discovery provider.

Every provider (official ATS JSON, HTTPX feeds, Scrapling HTML extraction, optional Crawl4AI /
Firecrawl adapters) must return ``NormalizedJob`` rows so the shared catalog, deterministic
candidate matching and per-candidate queues see one shape regardless of source.

Public employer/vacancy information only — no candidate data belongs in this schema.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from core.common.public_listing import compute_shared_job_key, normalize_public_job_url
from core.direct.ats import detect_ats

_REMOTE_RE = re.compile(r"\b(remote|worldwide|anywhere|work from home|wfh|distributed)\b", re.I)
_EXPIRED_RE = re.compile(r"\b(position filled|job closed|no longer accepting|expired|filled)\b", re.I)
_SENIORITY_RE = re.compile(r"\b(intern|junior|senior|staff|principal|lead|director|vp|head)\b", re.I)

# Minimum fields required before a job can be stored / distributed.
REQUIRED_FIELDS: tuple[str, ...] = ("title", "apply_url")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def strip_html(text: str) -> str:
    """Cheap HTML → text for descriptions (keeps whitespace, drops tags/scripts)."""
    raw = str(text or "")
    if not raw:
        return ""
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = re.sub(r"&nbsp;", " ", raw)
    raw = re.sub(r"&amp;", "&", raw)
    raw = re.sub(r"\s+", " ", raw)
    return raw.strip()


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in re.split(r"[,;|\n]", value)]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(v).strip() for v in value]
    else:
        parts = [str(value).strip()]
    seen: list[str] = []
    for p in parts:
        if p and p not in seen:
            seen.append(p)
    return seen


@dataclass
class NormalizedJob:
    """One public vacancy in the canonical MK AutoApply discovery schema."""

    title: str = ""
    apply_url: str = ""
    company: str = ""
    location: str = ""
    remote_eligible: bool = False
    description: str = ""
    experience: str = ""
    required_skills: list[str] = field(default_factory=list)
    requisition_id: str = ""
    posted_at: str = ""
    salary: str = ""  # only when explicitly present in the source; never inferred
    employment_type: str = ""
    ats_provider: str = ""
    career_url: str = ""
    employer_domain: str = ""
    source_platform: str = ""
    source_provider: str = ""
    discovered_at: str = ""
    extraction_confidence: float = 0.0
    selector_version: str = ""
    expired: bool = False
    content_hash: str = ""
    job_key: str = ""
    raw_meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _domain_of(url: str) -> str:
    try:
        host = (urlparse(url or "").hostname or "").lower()
    except ValueError:
        host = ""
    return host[4:] if host.startswith("www.") else host


def _guess_remote(title: str, location: str, flag: Any) -> bool:
    if isinstance(flag, bool):
        return flag
    if isinstance(flag, str) and flag.strip():
        return flag.strip().lower() in {"1", "true", "yes", "remote"}
    return bool(_REMOTE_RE.search(f"{title} {location}"))


def normalize_job(
    raw: dict[str, Any],
    *,
    provider: str = "",
    source_platform: str = "",
    default_company: str = "",
    default_location: str = "",
    confidence: float | None = None,
    selector_version: str = "",
    base_url: str = "",
) -> NormalizedJob:
    """Normalize a provider-specific raw dict into the canonical ``NormalizedJob``."""
    get = lambda *keys: next((raw.get(k) for k in keys if raw.get(k) not in (None, "")), "")  # noqa: E731
    title = str(get("title", "job_title", "name", "text") or "").strip()
    url = str(get("apply_url", "url", "job_url", "absolute_url", "hostedUrl", "applicationUrl") or "").strip()
    if url and base_url and not url.startswith(("http://", "https://")):
        from urllib.parse import urljoin

        url = urljoin(base_url if base_url.endswith("/") else base_url + "/", url) if url.startswith("/") else urljoin(base_url, url)
    career = str(get("career_url", "original_url", "employer_url") or "").strip()
    company = str(get("company", "employer", "company_name", "organization") or default_company or "").strip()
    location = str(get("location", "job_location", "city") or default_location or "").strip()
    if isinstance(location, dict):
        location = str(location.get("name") or location.get("location_str") or "").strip()
    description = strip_html(str(get("description", "job_description", "content", "description_html") or ""))
    ats = str(get("ats_provider", "ats", "vendor") or "").strip().lower()
    if ats.startswith(("boards_api:", "lever_api:", "ashby_api:")):
        ats = ""
    canonical_url = normalize_public_job_url(url)
    canonical_career = normalize_public_job_url(career or url)
    if not ats:
        ats = detect_ats(canonical_career or canonical_url)
    employer_domain = str(get("employer_domain", "company_domain", "domain") or "").strip().lower()
    if not employer_domain:
        host = _domain_of(canonical_url)
        if host and ats and ats not in {"custom"} and host not in {
            "boards.greenhouse.io", "boards-api.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com",
            "jobs.workable.com", "apply.workable.com", "jobs.smartrecruiters.com",
        }:
            employer_domain = host
    remote = _guess_remote(title, location, raw.get("remote_eligible", raw.get("remote")))
    expired = bool(raw.get("expired")) or bool(_EXPIRED_RE.search(title))
    skills = _clean_list(get("required_skills", "skills", "tags"))
    experience = str(get("experience", "experience_required", "seniority") or "").strip()
    if not experience:
        m = _SENIORITY_RE.search(title)
        experience = m.group(0).lower() if m else ""
    job = NormalizedJob(
        title=title,
        apply_url=canonical_url,
        company=company,
        location=location,
        remote_eligible=remote,
        description=description,
        experience=experience,
        required_skills=skills,
        requisition_id=str(get("requisition_id", "job_id", "id", "gh_jid") or "").strip(),
        posted_at=str(get("posted_at", "published_at", "first_published", "createdAt", "date") or "").strip(),
        salary=str(get("salary", "salary_range", "compensation") or "").strip(),
        employment_type=str(get("employment_type", "type", "commitment") or "").strip(),
        ats_provider=ats,
        career_url=canonical_career,
        employer_domain=employer_domain,
        source_platform=(source_platform or str(raw.get("source_platform") or raw.get("source") or provider or "")).strip().lower(),
        source_provider=provider,
        discovered_at=str(raw.get("discovered_at") or utc_now_iso()),
        extraction_confidence=float(confidence if confidence is not None else raw.get("extraction_confidence") or 0.0),
        selector_version=selector_version or str(raw.get("selector_version") or ""),
        expired=expired,
        raw_meta=dict(raw.get("raw_meta") or {}) if isinstance(raw.get("raw_meta"), dict) else {},
    )
    fingerprint = "|".join([
        job.apply_url,
        job.title.lower(),
        job.company.lower(),
        job.location.lower(),
        job.requisition_id,
        job.salary.lower(),
        job.employment_type.lower(),
        job.description[:400].lower(),
    ])
    job.content_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:24]
    job.job_key = compute_shared_job_key({
        "url": job.apply_url,
        "career_url": job.career_url,
        "employer_domain": job.employer_domain,
        "requisition_id": job.requisition_id,
    })
    return job


def validate_job(job: NormalizedJob) -> tuple[bool, list[str]]:
    """Return (ok, missing_fields) for a normalized job."""
    missing = [f for f in REQUIRED_FIELDS if not str(getattr(job, f) or "").strip()]
    if job.apply_url and not re.match(r"^https?://", job.apply_url, re.I):
        missing.append("apply_url_scheme")
    return (not missing), missing


def to_shared_catalog_row(job: NormalizedJob) -> dict[str, Any]:
    """Convert to the row shape accepted by ``ingest_shared_jobs`` / ``record_shared_job``."""
    return {
        "job_key": job.job_key,
        "title": job.title,
        "url": job.apply_url,
        "career_url": job.career_url or job.apply_url,
        "employer": job.company,
        "employer_domain": job.employer_domain,
        "location": job.location,
        "remote_eligible": job.remote_eligible,
        "ats_provider": job.ats_provider,
        "requisition_id": job.requisition_id,
        "source_platform": job.source_platform or job.source_provider,
        "discovered_at": job.posted_at or job.discovered_at,
        "expired": job.expired,
    }
