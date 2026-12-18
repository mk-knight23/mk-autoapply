"""Exact-job matching between a discovered listing and an employer career-page listing.

Outcomes are deliberately simple:

  EXACT_MATCH      requisition / job id in the URL matches
  VERIFIED_MATCH   normalised titles are equivalent and locations do not contradict
  AMBIGUOUS_MATCH  titles overlap but are not equivalent (never auto-apply)
  NOT_FOUND        nothing matches
  EXPIRED          the career listing says it is closed / no longer accepting

Only EXACT_MATCH / VERIFIED_MATCH may proceed (``should_proceed``).
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from urllib.parse import parse_qs, urlparse

EXACT_MATCH = "EXACT_MATCH"
VERIFIED_MATCH = "VERIFIED_MATCH"
AMBIGUOUS_MATCH = "AMBIGUOUS_MATCH"
NOT_FOUND = "NOT_FOUND"
EXPIRED = "EXPIRED"

_PROCEEDABLE = {EXACT_MATCH, VERIFIED_MATCH}
_PROCEEDABLE_STRICT = {EXACT_MATCH}

_SYNONYMS = (
    (r"\bgen\s*ai\b", "generative artificial intelligence"),
    (r"\bgenerative\s+ai\b", "generative artificial intelligence"),
    (r"\bai\b", "artificial intelligence"),
    (r"\bml\b", "machine learning"),
    (r"\bllms?\b", "large language model"),
    (r"\bsr\.?\b", "senior"),
    (r"\bjr\.?\b", "junior"),
    (r"\beng\.?\b", "engineer"),
    (r"\bswe\b", "software engineer"),
    (r"\bfull-?stack\b", "fullstack"),
    (r"\bback-?end\b", "backend"),
    (r"\bfront-?end\b", "frontend"),
)

_EXPIRED_MARKERS = (
    "no longer accepting applications",
    "this job is no longer available",
    "position has been filled",
    "job posting has expired",
    "this posting is closed",
    "applications are closed",
)


def normalize_title(title: str) -> str:
    """Lowercase, expand common abbreviations (AI/ML/sr/full-stack…) and drop punctuation."""
    text = (title or "").lower().strip()
    if not text:
        return ""
    text = re.sub(r"[^a-z0-9+#\s-]", " ", text)
    for pattern, replacement in _SYNONYMS:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"[\-]", " ", text)
    # "artificial intelligence ai" expansions collapse duplicate tokens; sort so word order
    # differences (AI Full-Stack Engineer vs Full-Stack AI Engineer) compare equal.
    seen: list[str] = []
    for token in text.split():
        if token not in seen:
            seen.append(token)
    return " ".join(sorted(seen))


def extract_requisition_id(url_or_text: str) -> str:
    """Extract a requisition / job id from a URL or text (gh_jid, Lever UUID, Ashby UUID…)."""
    raw = str(url_or_text or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        for key in ("gh_jid", "job_id", "jid", "requisition_id", "req_id"):
            if qs.get(key):
                return str(qs[key][0]).strip()
        segments = [s for s in parsed.path.split("/") if s]
        for seg in reversed(segments):
            if re.fullmatch(r"\d{4,}", seg):
                return seg
            if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}", seg):
                return seg
            if re.fullmatch(r"[A-Za-z0-9]{6,32}", seg) and "lever" in (parsed.hostname or "").lower():
                return seg
            if re.fullmatch(r"[0-9a-fA-F]{16,}", seg):
                return seg
        # /jobs/12345-slug
        m = re.search(r"/jobs?/(\d{3,})(?:[-/]|$)", parsed.path + "/")
        if m:
            return m.group(1)
    except Exception:
        pass
    m = re.search(r"\b(?:req(?:uisition)?\s*(?:id|#|number)?\s*[:#]?\s*)([A-Za-z0-9-]{3,})", raw, re.I)
    return m.group(1) if m else ""


def titles_equivalent(a: str, b: str) -> bool:
    """True when two titles normalise to the same token set (order-insensitive)."""
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return False
    return set(na.split()) == set(nb.split())


def title_similarity(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def is_expired_text(text: str) -> bool:
    low = (text or "").lower()
    return any(m in low for m in _EXPIRED_MARKERS)


def match_job(job: dict, listing: dict) -> str:
    """Compare a discovered job with an employer career-page listing.

    ``job`` and ``listing`` dicts may carry: ``title``, ``url`` (or ``job_url``),
    ``requisition_id``, ``location``, ``remote``, ``expired`` / ``text``.
    """
    if listing.get("expired") or is_expired_text(str(listing.get("text") or "")):
        return EXPIRED
    if not listing:
        return NOT_FOUND

    job_req = str(job.get("requisition_id") or "").strip() or extract_requisition_id(
        str(job.get("external_url") or job.get("offsite_url") or job.get("url") or "")
    )
    listing_req = str(listing.get("requisition_id") or "").strip() or extract_requisition_id(
        str(listing.get("url") or listing.get("job_url") or "")
    )
    if job_req and listing_req and job_req.lower() == listing_req.lower():
        return EXACT_MATCH

    if titles_equivalent(str(job.get("title") or ""), str(listing.get("title") or "")):
        job_loc = str(job.get("location") or "").lower()
        listing_loc = str(listing.get("location") or job_loc).lower()
        remote_ok = bool(job.get("remote", True)) or "remote" in listing_loc
        if remote_ok or not job_loc or not listing_loc or job_loc in listing_loc or listing_loc in job_loc:
            return VERIFIED_MATCH

    if title_similarity(str(job.get("title") or ""), str(listing.get("title") or "")) >= 0.7:
        return AMBIGUOUS_MATCH
    return NOT_FOUND


def should_proceed(outcome: str, require_verified: bool = True) -> bool:
    """Only exact/verified matches may auto-submit; strict mode accepts exact only."""
    if require_verified:
        return outcome in _PROCEEDABLE
    return outcome in _PROCEEDABLE or outcome == AMBIGUOUS_MATCH
