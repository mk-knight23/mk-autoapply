"""Shared recording of direct/offsite application outcomes.

Kept out of ``scripts/run.py`` so runners stay thin and the ambiguous-outcome
policy lives in exactly one place.
"""

from __future__ import annotations

from typing import Any, Callable

from core.common import company_guard
from core.common.lifecycle import is_ambiguous_outcome


def record_direct_result(
    dres: dict[str, Any],
    *,
    platform: str,
    job_id: str,
    title: str,
    company: str,
    listing_url: str,
    target_url: str,
    csv_path: str,
    counts: dict[str, int],
    state: Any,
    throttle: Any,
    log_application: Callable[..., Any],
    tag: str = "",
) -> str:
    """Record a direct-apply result; release the claim unless the outcome is uncertain.

    Returns the operator-facing summary line.
    """
    dst = str(dres.get("status") or "skipped")
    reason = str(dres.get("reason") or "")
    ambiguous = is_ambiguous_outcome(dst, reason)
    if dst != "submitted" and not ambiguous:
        company_guard.release_company(
            company, csv_path=csv_path, title=title, url=target_url, job_id=job_id
        )
    if ambiguous:
        status = "submission_unknown"
    elif dst == "failed":
        status = "failed"
    elif dst == "submitted":
        status = "submitted"
    else:
        status = "skipped"
    log_application(
        platform=platform, job_id=job_id, title=title, company=company,
        url=listing_url, status=status, reason=reason,
        application_id=str(dres.get("application_id") or ""), csv_path=csv_path,
    )
    counts[status] = counts.get(status, 0) + 1
    _terminal_direct_skip = status == "skipped" and (
        reason in {
            "expired_posting",
            "no_submit_button",
            "career_target_expired",
            "career_target_not_found",
            "already_applied",
        }
        or reason.startswith(("ineligible_eligibility:", "red_qualification_blocker:", "job_match_"))
    )
    if status in ("submitted", "submission_unknown") or _terminal_direct_skip:
        state.mark_completed(platform, job_id)
    if status == "submitted":
        throttle.record_apply()
    detail = f" ({reason})" if reason else ""
    return f"[{tag or platform} direct] {dst}: {title} @ {company} ats={dres.get('ats')}{detail}"
