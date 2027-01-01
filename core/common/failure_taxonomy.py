"""Classification of historical ledger outcomes into cause buckets.

The application ledger (``applications.csv``) stores free-text ``reason`` strings
written by many different drivers over time.  Conversion analysis, the dashboard
and platform health all need the same answer to three questions:

* Is this outcome a **legitimate exclusion** (policy / candidate ineligibility),
  a **technical failure** we can engineer away, an **ambiguous submission**
  (never retried), or an **external limit** outside our control?
* Is it **recoverable** — could better code produce a legitimate application
  from the same job today?
* Which engineering area owns the fix?

This module is the single source of truth for those answers.  It is pure and
side-effect free so it can run over historical ledgers read-only and be tested
without any browser or database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

# --------------------------------------------------------------------------- buckets

LEGIT_EXCLUSION = "legit_exclusion"
INELIGIBLE = "ineligible"
POLICY = "policy_dedupe"
AMBIGUOUS = "ambiguous_submission"
TECHNICAL = "technical_failure"
ROUTING_GAP = "routing_gap"
ANSWER_GAP = "answer_gap"
EXTERNAL = "external_limit"
DRY_RUN = "dry_run"
SUBMITTED = "submitted"

#: Recoverability tiers used in the recovery backlog.
REC_HIGH = "high"
REC_MEDIUM = "medium"
REC_LOW = "low"
REC_NONE = "none"

VALID_BUCKETS = (
    LEGIT_EXCLUSION,
    INELIGIBLE,
    POLICY,
    AMBIGUOUS,
    TECHNICAL,
    ROUTING_GAP,
    ANSWER_GAP,
    EXTERNAL,
    DRY_RUN,
    SUBMITTED,
)

#: Outcome vocabulary used for reporting (mirrors the engine's decision set).
OUTCOME_APPLY = "APPLY"
OUTCOME_REVIEW = "REVIEW"
OUTCOME_RECOVERABLE = "RECOVERABLE"
OUTCOME_INELIGIBLE = "INELIGIBLE"
OUTCOME_DUPLICATE = "DUPLICATE"
OUTCOME_EXPIRED = "EXPIRED"
OUTCOME_AUTH_REQUIRED = "AUTH_REQUIRED"
OUTCOME_VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
OUTCOME_TECHNICAL_FAILURE = "TECHNICAL_FAILURE"
OUTCOME_UNKNOWN_SUBMISSION = "UNKNOWN_SUBMISSION"


@dataclass(frozen=True)
class Cause:
    """A single classified cause of a lost (or kept) application opportunity."""

    code: str
    bucket: str
    recoverability: str
    outcome: str
    area: str
    description: str
    fix: str = ""
    extra: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "bucket": self.bucket,
            "recoverability": self.recoverability,
            "outcome": self.outcome,
            "area": self.area,
            "description": self.description,
            "fix": self.fix,
        }


def _cause(
    code: str,
    bucket: str,
    recoverability: str,
    outcome: str,
    area: str,
    description: str,
    fix: str = "",
) -> Cause:
    return Cause(code, bucket, recoverability, outcome, area, description, fix)


# --------------------------------------------------------------------------- rules
# Order matters: the first matching rule wins, so specific patterns come first.

_RULES: list[tuple[str, Cause]] = [
    # -- terminal/kept outcomes -------------------------------------------------
    (r"^submitted$", _cause("submitted", SUBMITTED, REC_NONE, OUTCOME_APPLY, "none", "Submitted and confirmed")),
    (r"^dry_run$", _cause("dry_run", DRY_RUN, REC_NONE, OUTCOME_APPLY, "none", "Dry run (no submission attempted)")),
    # -- ambiguous submissions: never retried ------------------------------------
    (
        r"incomplete_after_submit|submission_unknown|ashby_unknown_result|_unknown_after_submit|"
        r"^needs_review$|already_applied_after_submit|unknown_result",
        _cause(
            "ambiguous_submission",
            AMBIGUOUS,
            REC_NONE,
            OUTCOME_UNKNOWN_SUBMISSION,
            "verification",
            "Form was submitted but the outcome could not be confirmed",
            "Reconcile with employer evidence; never auto-retry",
        ),
    ),
    (
        r"_no_confirmation$|no_confirmation" ,
        _cause(
            "no_confirmation",
            AMBIGUOUS,
            REC_NONE,
            OUTCOME_UNKNOWN_SUBMISSION,
            "verification",
            "Submit clicked but no confirmation page/message was detected",
            "Improve confirmation detection; treat as unknown until reconciled",
        ),
    ),
    # -- policy deduplication ----------------------------------------------------
    (
        r"^company_already_applied|company_already_applied",
        _cause(
            "company_already_applied",
            POLICY,
            REC_NONE,
            OUTCOME_DUPLICATE,
            "company_guard",
            "A confirmed submission already exists for this company",
            "Policy by design",
        ),
    ),
    (
        r"^company_already_attempted",
        _cause(
            "company_already_attempted",
            POLICY,
            REC_LOW,
            OUTCOME_DUPLICATE,
            "company_guard",
            "Company has prior history; only submission-evidenced history blocks under the retry policy",
            "Retry policy already relaxes non-submission history",
        ),
    ),
    (
        r"^requisition_already_applied|already_applied$",
        _cause("requisition_already_applied", POLICY, REC_NONE, OUTCOME_DUPLICATE, "dedupe", "Same requisition already applied"),
    ),
    # -- candidate ineligibility / hard restrictions -----------------------------
    (
        r"^outside_target_roles",
        _cause("outside_target_roles", LEGIT_EXCLUSION, REC_NONE, OUTCOME_INELIGIBLE, "eligibility", "Job title clearly outside candidate target roles"),
    ),
    (
        r"^role_seniority_mismatch",
        _cause("role_seniority_mismatch", LEGIT_EXCLUSION, REC_LOW, OUTCOME_INELIGIBLE, "eligibility", "Seniority heuristic rejected the title"),
    ),
    (
        r"^ineligible_eligibility|^red_qualification_blocker|^citizenship_or_clearance|^remote_us_only|"
        r"^location_review|^location_mismatch|^no_sponsorship|^needs_work_authorization",
        _cause("ineligible_restriction", INELIGIBLE, REC_NONE, OUTCOME_INELIGIBLE, "eligibility", "Hard candidate restriction (authorization/location/clearance)"),
    ),
    (
        r"naukrigulf_login_required|needs_login|^auth_required|not_logged_in|logged_out|session_expired|"
        r"^login_required|auth_wall",
        _cause("auth_required", EXTERNAL, REC_LOW, OUTCOME_AUTH_REQUIRED, "auth", "Portal session signed out"),
    ),
    (
        r"email_verification|verification_wall|verify_email|verification_required|needs_verification",
        _cause("verification_required", EXTERNAL, REC_LOW, OUTCOME_VERIFICATION_REQUIRED, "auth", "Employer email-verification wall"),
    ),
    (
        r"captcha|datadome|cloudflare|human_verification|challenge_required|verify_you_are_human",
        _cause("human_verification", EXTERNAL, REC_NONE, OUTCOME_AUTH_REQUIRED, "auth", "Anti-bot / human verification challenge"),
    ),
    # -- expired / unreachable postings ------------------------------------------
    (
        r"expired_posting|posting_closed|job_expired|no_longer_accepting|domain_unreachable|ERR_NAME_NOT_RESOLVED|"
        r"ERR_CONNECTION_REFUSED|ERR_CERT_|ERR_SSL|404|job_not_found|removed",
        _cause("expired_posting", LEGIT_EXCLUSION, REC_NONE, OUTCOME_EXPIRED, "discovery", "Posting/domain no longer exists"),
    ),
    # -- routing gaps: direct employer routes ------------------------------------
    (
        r"unavailable_offsite_ats|offsite_ats|offsite_apply|offsite_link|external_ats",
        _cause(
            "unavailable_offsite_ats",
            ROUTING_GAP,
            REC_HIGH,
            OUTCOME_RECOVERABLE,
            "direct_career",
            "Aggregator job routes to an employer/ATS site the direct engine did not complete",
            "Resolve employer ATS URL and apply through the direct career engine",
        ),
    ),
    (
        r"^no_submit_button|no_submit_button|apply_button_missing|no_apply_button|form_not_found|no_form",
        _cause(
            "no_submit_button",
            ROUTING_GAP,
            REC_MEDIUM,
            OUTCOME_RECOVERABLE,
            "direct_career",
            "Page opened but no usable application form/submit control was found",
            "Follow the apply link / recover embedded ATS form",
        ),
    ),
    (
        r"has_custom_questions_cover_letter_only|custom_questions_cover_letter",
        _cause(
            "essay_questions",
            ANSWER_GAP,
            REC_MEDIUM,
            OUTCOME_REVIEW,
            "answer_intelligence",
            "Form needs free-text/essay answers with no approved content block",
            "Compose approved evidence-backed essay answers per question intent",
        ),
    ),
    # -- answer gaps -------------------------------------------------------------
    (
        r"unanswered_required_question|required_field_empty|missing_required|unanswered_question|"
        r"_validation:|validation_banner|form_validation",
        _cause(
            "unanswered_required_question",
            ANSWER_GAP,
            REC_HIGH,
            OUTCOME_RECOVERABLE,
            "answer_intelligence",
            "A required question had no resolvable candidate answer",
            "Extend intent matcher + approved answer bank",
        ),
    ),
    # -- technical failures: browser / network / timeouts ------------------------
    (
        r"Target page, context or browser has been closed|TargetClosed|ERR_ABORTED|net::ERR_|"
        r"Timeout \d+ms exceeded|TimeoutError|browser_connect|connect_over_cdp|CDP|chrome_died|browser crashed",
        _cause(
            "browser_infrastructure",
            TECHNICAL,
            REC_HIGH,
            OUTCOME_TECHNICAL_FAILURE,
            "browser_reliability",
            "Browser tab/process was lost or navigation timed out before submission",
            "Tab recovery, bounded retry of pre-submit navigation, worker recycle",
        ),
    ),
    (
        r"^form_not_ready|form_did_not_load|not_ready|confirmation_baseline_unavailable",
        _cause("form_not_ready", TECHNICAL, REC_HIGH, OUTCOME_TECHNICAL_FAILURE, "form_engine", "Application form never became ready to fill"),
    ),
    # -- external limits ---------------------------------------------------------
    (
        r"GraphQL errors during CreateJobApplication|reached.*(limit|cap)|rate.?limit|429|too many requests|"
        r"active-application cap|account_cap|quota|daily limit",
        _cause("platform_limit", EXTERNAL, REC_NONE, OUTCOME_REVIEW, "rate_limits", "Platform rate/volume limit hit"),
    ),
    (
        r"GraphQL HTTP 40[13]|HTTP 40[13]|forbidden|unauthorized|blocked_by_platform",
        _cause("platform_block", EXTERNAL, REC_NONE, OUTCOME_AUTH_REQUIRED, "rate_limits", "Platform returned an authorization/blocking response"),
    ),
]

_COMPILED: list[tuple[re.Pattern[str], Cause]] = [(re.compile(p, re.IGNORECASE), c) for p, c in _RULES]

_UNKNOWN = _cause(
    "unclassified",
    TECHNICAL,
    REC_LOW,
    OUTCOME_REVIEW,
    "triage",
    "Reason string did not match a known cause",
)


def classify_outcome(status: str, reason: str = "") -> Cause:
    """Classify one ledger row's ``(status, reason)`` into a :class:`Cause`."""
    status_norm = (status or "").strip().lower()
    reason_norm = (reason or "").strip()

    if status_norm == "submitted":
        return _COMPILED[0][1]
    if status_norm == "dry_run":
        return _COMPILED[1][1]

    # Post-submit ambiguous states always require reconciliation before retry.
    if status_norm in {"submission_unknown", "needs_review"}:
        return _COMPILED[2][1]

    haystack = f"{status_norm} {reason_norm}".strip()
    for status_specific in (status_norm, reason_norm, haystack):
        if not status_specific:
            continue
        for pattern, cause in _COMPILED[2:]:
            if pattern.search(status_specific):
                return cause
    return _UNKNOWN


def is_recoverable(cause: Cause) -> bool:
    """True when better code could legitimately produce an application today."""
    return cause.recoverability in {REC_HIGH, REC_MEDIUM}


def is_submission_evidence(status: str) -> bool:
    """True when a ledger row proves the employer may have received an application."""
    return (status or "").strip().lower() in {
        "submitted",
        "submission_unknown",
        "needs_review",
        "modal_incomplete_after_submit",
        "ashby_unknown_result_after_submit",
    }


def normalize_reason_code(reason: str) -> str:
    """Collapse a free-text reason into a stable grouping key for counting.

    Numbers, long hex ids and the trailing detail after a field label are
    removed so "unanswered_required_question: School*" and
    "unanswered_required_question: School" group together.
    """
    text = (reason or "").strip()
    if not text:
        return "(empty)"
    text = re.split(r"\n", text)[0]
    text = re.sub(r"https?://\S+", "<url>", text)
    text = re.sub(r"\b\d{3,}\b", "<n>", text)
    text = re.sub(r"\s+", " ", text)
    return text[:100]


def summarize(reasons: Iterable[tuple[str, str]]) -> dict[str, dict[str, int]]:
    """Group an iterable of ``(status, reason)`` pairs by cause code."""
    out: dict[str, dict[str, int]] = {}
    for status, reason in reasons:
        cause = classify_outcome(status, reason)
        row = out.setdefault(cause.code, {"rows": 0, "recoverable": int(is_recoverable(cause))})
        row["rows"] += 1
    return out
