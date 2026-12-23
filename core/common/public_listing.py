"""Pure public listing identity helpers shared by discovery, company guard, and previews."""

import hashlib
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_TRACKING_PARAM_PREFIXES = ("utm_", "mc_")
_TRACKING_PARAMS = frozenset({
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "ref",
    "referrer",
    "source",
    "src",
    "trk",
    "trkcampaign",
    "trackingid",
    "clickid",
    "fbclid",
    "gclid",
    "lever-source",
    "lever-origin",
})
_EXPIRED_TITLE_RE = re.compile(r"\b(position filled|job closed|no longer accepting|expired)\b", re.I)


def canonicalize_job_url(url: str, *, include_scheme: bool = True) -> str:
    """Canonicalize a job URL while preserving case-sensitive paths and meaningful query IDs.

    - Normalizes scheme and host to lowercase and strips a leading ``www.``.
    - Preserves path case (some ATS tokens/slugs are case-sensitive) and strips trailing ``/``.
    - Drops fragments and tracking query params (``utm_*``, ``mc_*``, ``lever-source``, etc.).
    - Sorts remaining meaningful query params (e.g. ``gh_jid``, ``gh_src``, ``job_id``).
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    except Exception:
        return raw.lower()
    scheme = (parsed.scheme or "https").lower()
    netloc = (parsed.netloc or "").lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if not include_scheme:
        path = re.sub(r"/+$", "", parsed.path or "")
    else:
        path = parsed.path.rstrip("/") if parsed.path not in ("", "/") else parsed.path
    kept_params = [
        (k.lower(), v)
        for k, v in parse_qsl(parsed.query or "", keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
        and not any(k.lower().startswith(p) for p in _TRACKING_PARAM_PREFIXES)
    ]
    kept_params.sort()
    query = urlencode(kept_params)
    if include_scheme:
        return urlunparse((scheme, netloc, path, "", query, ""))
    return f"{netloc}{path}" + (f"?{query}" if query else "")


def normalize_public_job_url(url: str) -> str:
    """Canonicalize a public job URL (preserving scheme) for discovery deduplication."""
    return canonicalize_job_url(url, include_scheme=True)


def compute_shared_job_key(job: dict[str, Any]) -> str:
    """Compute a deterministic deduplication key from canonical URL or domain + requisition."""
    canon_url = normalize_public_job_url(str(job.get("career_url") or job.get("url") or ""))
    req = str(job.get("requisition_id") or "").strip().lower()
    domain = str(job.get("employer_domain") or "").strip().lower()
    if domain and req:
        basis = f"req|{domain}|{req}"
    elif canon_url:
        basis = f"url|{canon_url}"
    else:
        basis = f"meta|{domain}|{str(job.get('employer') or '').strip().lower()}|{str(job.get('title') or '').strip().lower()}"
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:20]
    return f"sj_{digest}"
