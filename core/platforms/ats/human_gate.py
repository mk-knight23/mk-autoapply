"""Human-in-the-loop gate for ATS application results.

A single choke point (``handle_result``) called by ``overflow.apply_overflow_item`` after
any ATS driver returns. When the driver reports a blocker only a human can resolve
(CAPTCHA, login/OTP wall, an unanswered required question, a validation error, an
uncertain submission), the gate:

  * keeps the live tab open and marks it PROTECTED,
  * records a durable intervention + checkpoint and notifies the owner,
  * BLOCKS the worker (no navigation to the next job) until the owner answers,
  * re-inspects the page and continues from the same step (submit → verify), or
    re-runs the driver on an explicit RETRY, or returns skipped on SKIP/CLOSE.

When the feature is disabled the result is returned untouched (legacy behaviour).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

_TERMINAL = {"submitted", "submission_unknown", "dry_run"}


def _stop_requested() -> bool:
    """True when the owner's STOP/PAUSE kill switch exists for this candidate."""
    try:
        from core.common.human_intervention import get as _get  # noqa: F401  (import check only)
    except Exception:
        pass
    for env in ("MK_CANDIDATE_STOP_FILE",):
        p = os.environ.get(env)
        if p and Path(p).exists():
            return True
    return False


def _checkpoint(item: dict[str, Any], result: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    cp = {
        "candidate_id": os.environ.get("MK_CANDIDATE", ""),
        "job_id": str(item.get("id") or ""),
        "platform": str(item.get("ats") or item.get("platform") or "ats"),
        "employer": str(item.get("company") or ""),
        "job_title": str(item.get("title") or ""),
        "job_url": str(item.get("url") or ""),
        "step": "form_filled_blocked",
        "filled_fields": int(result.get("filled") or 0),
        "blocker_status": str(result.get("status") or ""),
        "blocker_reason": str(result.get("reason") or "")[:200],
        "submission_status": "not_submitted",
    }
    if extra:
        cp.update(extra)
    return cp


def handle_result(
    result: dict[str, Any],
    *,
    page: Any,
    company: str = "",
    job_title: str = "",
    job_url: str = "",
    family: str = "",
    item: dict[str, Any] | None = None,
    driver: Any = None,
    retry_call: Callable[[], dict[str, Any]] | None = None,
    max_rounds: int = 6,
) -> dict[str, Any]:
    """Gate one ATS driver result through the human-intervention workflow."""
    try:
        from core.common import human_intervention as HI
    except Exception:
        return result
    item = item or {"id": "", "url": job_url, "company": company, "title": job_title, "ats": family}
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    issue = HI.needs_human(status, reason)
    if not issue:
        return result

    rounds = 0
    while issue and rounds < max_rounds:
        rounds += 1
        rec = HI.request_intervention(
            platform=f"ats:{family}" if family else "ats",
            company=company,
            job_title=job_title,
            job_url=job_url,
            issue_type=issue,
            blocker=reason,
            step="application form filled — blocked on a human-resolvable issue",
            page=page,
            checkpoint=_checkpoint(item, result, {"round": rounds}),
        )
        if rec is None:
            return result
        if os.environ.get("MK_NONBLOCKING_INTERVENTION") == "1":
            # Keep the exact tab PROTECTED & preserved for the human, persist the
            # checkpoint, and release this worker's execution lane immediately so
            # other jobs on the same ATS family continue uninterrupted.
            return {
                "status": "blocked",
                "reason": f"human_intervention_queued:{rec['id']}:{issue}",
                "human_intervention_id": rec["id"],
                "issue_type": issue,
                "url": job_url,
                "tab_protected": True,
                "filled": int(result.get("filled") or 0),
            }
        outcome = HI.wait_for_resolution(str(rec["id"]), stop_when=_stop_requested)
        rec = HI.get(str(rec["id"])) or rec
        resolution = str(rec.get("resolution") or "")
        if issue == "email_verification":
            # The submit already landed; a retry would duplicate the application. The human
            # confirms the email in the inbox and the job stays an uncertain outcome.
            if outcome == "skipped":
                return {"status": "skipped", "reason": f"human_skipped:{rec['id']}", "url": job_url}
            if outcome == "closed":
                return {"status": "skipped", "reason": f"human_closed:{rec['id']}", "url": job_url,
                        "tab_closed": True}
            if outcome == "resolved":
                return {"status": "submission_unknown",
                        "reason": f"{family or 'ats'}_email_verification_required",
                        "url": job_url, "human_intervention_id": rec["id"],
                        "awaiting_email_verification": True}
            return {"status": "submission_unknown",
                    "reason": f"email_verification_pending:{rec['id']}", "url": job_url}
        if outcome == "resolved" and resolution == "human_retry":
            if retry_call is None:
                return {"status": "blocked", "reason": f"human_retry_unavailable:{rec['id']}", "url": job_url}
            try:
                result = retry_call() or result
            except Exception as exc:  # noqa: BLE001
                return {"status": "failed", "reason": f"human_retry_failed:{type(exc).__name__}", "url": job_url}
            status = str(result.get("status") or "")
            reason = str(result.get("reason") or "")
            issue = HI.needs_human(status, reason)
            if status in _TERMINAL and not issue:
                return result
            continue
        if outcome == "resolved" and issue in {"captcha", "authentication", "otp", "form_problem",
                                                "document_upload"} and retry_call is not None:
            # Nothing was filled while the page was blocked (CAPTCHA at load, login wall,
            # upload prompt): after the human clears it, re-run the driver on the now-open
            # page instead of trying to "resume" a form that was never filled.
            try:
                result = retry_call() or result
            except Exception as exc:  # noqa: BLE001
                return {"status": "failed", "reason": f"human_retry_failed:{type(exc).__name__}", "url": job_url}
            status = str(result.get("status") or "")
            reason = str(result.get("reason") or "")
            issue = HI.needs_human(status, reason)
            if status in _TERMINAL and not issue:
                return result
            continue
        if outcome == "resolved":
            if issue == "uncertain_submission":
                return {**result, "status": "submitted", "reason": "owner_confirmed_after_submit",
                        "human_intervention_id": rec["id"]}
            # Owner says DONE: verify the blocker is gone on the live page, then submit.
            try:
                from core.platforms.ats.human_resume import resume_submission

                state = resume_submission(page, family=family)
            except Exception as exc:  # noqa: BLE001
                logger.warning("human_resume failed: %s", type(exc).__name__)
                state = {"status": "failed", "reason": f"resume_error:{type(exc).__name__}", "url": job_url}
            status = str(state.get("status") or "")
            reason = str(state.get("reason") or "")
            issue2 = HI.needs_human(status, reason)
            if status == "submitted":
                return {**state, "human_intervention_id": rec["id"]}
            if status == "submission_unknown":
                # Keep the tab protected and ask the owner to confirm on the page.
                result = state
                reason = reason or "submission_unknown"
                issue = "uncertain_submission"
                continue
            if issue2:
                result = state
                issue = issue2
                reason = reason
                continue
            return {**state, "human_intervention_id": rec["id"]}
        if outcome == "skipped":
            return {"status": "skipped", "reason": f"human_skipped:{rec['id']}", "url": job_url}
        if outcome == "closed":
            return {"status": "skipped", "reason": f"human_closed:{rec['id']}", "url": job_url,
                    "tab_closed": True}
        # paused (STOP/PAUSE kill switch) or timeout — keep the tab protected, leave the job pending
        return {"status": "blocked", "reason": f"human_intervention_waiting:{rec['id']}", "url": job_url}
    return result
