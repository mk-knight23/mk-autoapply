"""Direct Career Apply: resolve a discovered job to the employer's own application page.

Pipeline: discover -> extract job -> check duplicates -> resolve employer application URL ->
detect ATS -> fill via the ATS driver (or generic form handler) -> submit -> verify -> record.

The package is dependency-light at import time (no Playwright import) so every script and
test can import it cheaply; the browser-touching parts receive a ``page`` from the caller.
"""

from __future__ import annotations

from core.direct.ats import detect_ats, is_supported_ats, SUPPORTED_ATS, ATS_NAMES
from core.direct.matching import (
    EXACT_MATCH,
    VERIFIED_MATCH,
    AMBIGUOUS_MATCH,
    NOT_FOUND,
    EXPIRED,
    extract_requisition_id,
    match_job,
    normalize_title,
    should_proceed,
)
from core.direct.resolver import (
    CareerCache,
    career_url_candidates,
    resolve_career_target,
)
from core.direct.statuses import (
    ALL_STATUSES,
    APPLIED_DIRECT,
    APPLIED_PORTAL,
    to_ledger_status,
    to_vocab_status,
)

__all__ = [
    "ALL_STATUSES",
    "AMBIGUOUS_MATCH",
    "APPLIED_DIRECT",
    "APPLIED_PORTAL",
    "ATS_NAMES",
    "CareerCache",
    "EXACT_MATCH",
    "EXPIRED",
    "NOT_FOUND",
    "SUPPORTED_ATS",
    "VERIFIED_MATCH",
    "career_url_candidates",
    "detect_ats",
    "extract_requisition_id",
    "is_supported_ats",
    "match_job",
    "normalize_title",
    "resolve_career_target",
    "should_proceed",
    "to_ledger_status",
    "to_vocab_status",
]
