"""Pure public listing identity helpers shared by discovery and offline previews."""

import hashlib
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_TRACKING_PARAM_PREFIXES = ("utm_", "mc_")
_TRACKING_PARAMS = frozenset({"ref", "referrer", "source", "src", "trk", "trkcampaign", "fbclid", "gclid"})
_EXPIRED_TITLE_RE = re.compile(r"\b(position filled|job closed|no longer accepting|expired)\b", re.I)


def normalize_public_job_url(url: str) -> str:
    """Canonicalize a public job URL by stripping tracking query parameters and fragments."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    netloc = (parsed.netloc or "").lower()
    path = parsed.path.rstrip("/") if parsed.path not in ("", "/") else parsed.path
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS and not any(k.lower().startswith(p) for p in _TRACKING_PARAM_PREFIXES)
    ]
    kept_params.sort()
    query = urlencode(kept_params)
    return urlunparse((scheme, netloc, path, "", query, ""))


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
