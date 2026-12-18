"""Application status vocabulary for the direct-career pipeline, mapped to ledger statuses.

The ledger (``applications.csv``) keeps its stable status column
(``submitted/skipped/failed/dry_run/blocked/awaiting_submit/submission_unknown/needs_review``)
for backward compatibility with the dashboard and existing tooling; the richer
direct-career vocabulary lives in the result dicts (``vocab_status``) and the dashboard data.
"""

from __future__ import annotations

DISCOVERED = "DISCOVERED"
CAREER_SEARCHING = "CAREER_SEARCHING"
CAREER_FOUND = "CAREER_FOUND"
JOB_MATCHED = "JOB_MATCHED"
ATS_DETECTED = "ATS_DETECTED"
FORM_FILLING = "FORM_FILLING"
READY_TO_SUBMIT = "READY_TO_SUBMIT"
SUBMITTING = "SUBMITTING"
APPLIED_DIRECT = "APPLIED_DIRECT"
APPLIED_PORTAL = "APPLIED_PORTAL"
NEEDS_REVIEW = "NEEDS_REVIEW"
ALREADY_APPLIED = "ALREADY_APPLIED"
EXPIRED = "EXPIRED"
BLOCKED = "BLOCKED"
FAILED = "FAILED"
SUBMISSION_UNCERTAIN = "SUBMISSION_UNCERTAIN"

ALL_STATUSES = (
    DISCOVERED,
    CAREER_SEARCHING,
    CAREER_FOUND,
    JOB_MATCHED,
    ATS_DETECTED,
    FORM_FILLING,
    READY_TO_SUBMIT,
    SUBMITTING,
    APPLIED_DIRECT,
    APPLIED_PORTAL,
    NEEDS_REVIEW,
    ALREADY_APPLIED,
    EXPIRED,
    BLOCKED,
    FAILED,
    SUBMISSION_UNCERTAIN,
)

_LEDGER_MAP = {
    APPLIED_DIRECT: "submitted",
    APPLIED_PORTAL: "submitted",
    NEEDS_REVIEW: "needs_review",
    SUBMISSION_UNCERTAIN: "submission_unknown",
    ALREADY_APPLIED: "skipped",
    EXPIRED: "skipped",
    BLOCKED: "blocked",
    FAILED: "failed",
    READY_TO_SUBMIT: "dry_run",
    DISCOVERED: "skipped",
    CAREER_SEARCHING: "skipped",
    CAREER_FOUND: "skipped",
    JOB_MATCHED: "skipped",
    ATS_DETECTED: "skipped",
    FORM_FILLING: "skipped",
    SUBMITTING: "skipped",
}


def to_ledger_status(vocab_status: str) -> str:
    """Map a direct-career vocabulary status onto the ledger's status column."""
    return _LEDGER_MAP.get(str(vocab_status or "").upper(), "skipped")


def to_vocab_status(result: dict) -> str:
    """Derive a vocabulary status from a driver/engine result dict."""
    status = str((result or {}).get("status") or "").strip().lower()
    reason = str((result or {}).get("reason") or "").strip().lower()
    method = str((result or {}).get("application_method") or "").strip().lower()
    if status in ("submitted",):
        if "uncertain" in reason or "after_submit" in reason or "captcha" in reason:
            return SUBMISSION_UNCERTAIN
        return APPLIED_DIRECT if method != "portal" else APPLIED_PORTAL
    if status in ("submission_unknown",) or reason in (
        "captcha_after_submit",
        "ashby_unknown_result_after_submit",
        "ashby_no_confirmation",
        "unknown_result_after_submit",
        "timeout_after_submit",
    ):
        return SUBMISSION_UNCERTAIN
    if status in ("needs_review", "awaiting_submit"):
        return NEEDS_REVIEW
    if status == "blocked":
        return BLOCKED
    if status == "failed":
        return FAILED
    if "expired" in reason:
        return EXPIRED
    if reason in ("already_applied", "requisition_already_applied", "company_already_applied"):
        return ALREADY_APPLIED
    if status in ("dry_run", "ready"):
        return READY_TO_SUBMIT
    return DISCOVERED
