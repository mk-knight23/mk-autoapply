"""Evidence-backed application verification (SolidWorks automation-skill principles).

Execution is not confirmation: a click on Submit is only an *intent*, and a confirmed
application needs **fresh evidence** that matches the current candidate + job + attempt.

States:
  CONFIRMED             fresh, identity-matching confirmation evidence exists
  FAILED_BEFORE_SUBMIT  failure occurred before any submission attempt (safe to retry)
  VALIDATION_FAILED     form validation failed before submit (safe to retry)
  SUBMISSION_UNKNOWN    submission attempted, outcome not yet determined (never auto-retry)
  RECONCILIATION_REQUIRED  evidence missing/weak/stale — reconcile via history/email
  MANUAL_REVIEW         contradictory or rejected outcome needing a human

The ledger is append-only JSONL (never rewritten) so an outcome can always be audited.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

CONFIRMED = "CONFIRMED"
FAILED_BEFORE_SUBMIT = "FAILED_BEFORE_SUBMIT"
VALIDATION_FAILED = "VALIDATION_FAILED"
SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
MANUAL_REVIEW = "MANUAL_REVIEW"

STATES: tuple[str, ...] = (
    CONFIRMED,
    FAILED_BEFORE_SUBMIT,
    VALIDATION_FAILED,
    SUBMISSION_UNKNOWN,
    RECONCILIATION_REQUIRED,
    MANUAL_REVIEW,
)
RETRYABLE_STATES: frozenset[str] = frozenset({FAILED_BEFORE_SUBMIT, VALIDATION_FAILED})
POST_SUBMIT_STATES: frozenset[str] = frozenset({CONFIRMED, SUBMISSION_UNKNOWN, RECONCILIATION_REQUIRED, MANUAL_REVIEW})

# Evidence kinds strong enough to confirm (a bare screenshot never is).
STRONG_EVIDENCE_KINDS: frozenset[str] = frozenset(
    {"confirmation_page", "application_id", "employer_history", "email_receipt", "http_confirmation"}
)
_WEAK_EVIDENCE_KINDS = frozenset({"screenshot", "page_text"})

# Clock skew tolerated when comparing evidence time with intent time.
_FRESHNESS_SKEW_SEC = 2.0


def retry_allowed(state: str) -> bool:
    """Only pre-submission failures may be retried; post-submit states never auto-retry."""
    return state in RETRYABLE_STATES


@dataclass
class SubmissionIntent:
    attempt_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    candidate_id: str = ""
    job_id: str = ""
    employer_id: str = ""
    resume_version: str = ""
    answer_version: str = ""
    worker_id: str = ""
    browser_identity: str = ""
    url: str = ""
    platform: str = ""
    at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Evidence:
    kind: str  # confirmation_page | application_id | employer_history | email_receipt | http_confirmation | screenshot | page_text
    captured_at: float = 0.0
    text: str = ""
    url: str = ""
    application_id: str = ""
    http_status: int | None = None
    candidate_id: str = ""
    job_id: str = ""
    attempt_id: str = ""
    screenshot_path: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OutcomeDecision:
    attempt_id: str
    state: str
    reason: str
    accepted: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_evidence(intent: SubmissionIntent, ev: Evidence) -> tuple[bool, str]:
    """Evidence must be fresh, identity-matching and of a usable kind."""
    kind = str(ev.kind or "").strip().lower()
    if kind not in STRONG_EVIDENCE_KINDS and kind not in _WEAK_EVIDENCE_KINDS:
        return False, "unknown_evidence_kind"
    if ev.attempt_id and ev.attempt_id != intent.attempt_id:
        return False, "attempt_mismatch"
    if ev.candidate_id and intent.candidate_id and ev.candidate_id != intent.candidate_id:
        return False, "candidate_mismatch"
    if ev.job_id and intent.job_id and ev.job_id != intent.job_id:
        return False, "job_mismatch"
    captured = float(ev.captured_at or 0.0)
    if captured <= 0:
        return False, "missing_capture_time"
    if captured + _FRESHNESS_SKEW_SEC < intent.at:
        return False, "stale_evidence_before_intent"
    if kind == "email_receipt" and ev.candidate_id and intent.candidate_id and ev.candidate_id != intent.candidate_id:
        return False, "email_candidate_mismatch"
    return True, "valid"


def classify_outcome(
    intent: SubmissionIntent,
    evidence: list[Evidence],
    *,
    validation_failed: bool = False,
    pre_submit_error: str = "",
    explicit_rejection: bool = False,
    reconciliation_attempted: bool = False,
) -> OutcomeDecision:
    """Deterministically classify a submission attempt from fresh, matching evidence."""
    if validation_failed:
        return OutcomeDecision(intent.attempt_id, VALIDATION_FAILED, "form_validation_failed")
    if pre_submit_error:
        return OutcomeDecision(intent.attempt_id, FAILED_BEFORE_SUBMIT, f"pre_submit_error:{str(pre_submit_error)[:120]}")

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    strong: list[dict[str, Any]] = []
    for ev in evidence or []:
        ok, why = validate_evidence(intent, ev)
        row = {"kind": ev.kind, "application_id": ev.application_id, "captured_at": ev.captured_at, "why": why}
        if not ok:
            rejected.append(row)
            continue
        accepted.append(row)
        if str(ev.kind).lower() in STRONG_EVIDENCE_KINDS:
            strong.append(row)

    if explicit_rejection:
        if strong:
            return OutcomeDecision(intent.attempt_id, MANUAL_REVIEW, "explicit_rejection_with_confirmation_evidence",
                                    accepted=accepted, rejected=rejected)
        return OutcomeDecision(intent.attempt_id, MANUAL_REVIEW, "explicit_rejection_after_submit",
                                accepted=accepted, rejected=rejected)

    if strong:
        return OutcomeDecision(intent.attempt_id, CONFIRMED, "fresh_strong_evidence_matches_candidate_and_job",
                                accepted=accepted, rejected=rejected)

    if reconciliation_attempted:
        return OutcomeDecision(intent.attempt_id, RECONCILIATION_REQUIRED,
                                "no_confirming_evidence_after_reconciliation", accepted=accepted, rejected=rejected)
    return OutcomeDecision(intent.attempt_id, SUBMISSION_UNKNOWN,
                            "submitted_without_fresh_confirming_evidence", accepted=accepted, rejected=rejected)


# --------------------------------------------------------------------------- ledger


def _ledger_path(ledger_dir: str | Path, name: str) -> Path:
    p = Path(ledger_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p / name


def _append(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        fh.flush()


def record_intent(ledger_dir: str | Path, intent: SubmissionIntent) -> Path:
    path = _ledger_path(ledger_dir, "intents.jsonl")
    _append(path, {"type": "intent", **intent.to_dict()})
    return path


def record_outcome(ledger_dir: str | Path, decision: OutcomeDecision) -> Path:
    path = _ledger_path(ledger_dir, "outcomes.jsonl")
    _append(path, {"type": "outcome", **decision.to_dict()})
    return path


def read_ledger(ledger_dir: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (intents, outcomes) in append order. Corrupt lines are skipped safely."""
    base = Path(ledger_dir)
    out: list[list[dict[str, Any]]] = [[], []]
    for idx, name in enumerate(("intents.jsonl", "outcomes.jsonl")):
        path = base / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                out[idx].append(row)
    return out[0], out[1]


def latest_state(ledger_dir: str | Path, attempt_id: str) -> str | None:
    _intents, outcomes = read_ledger(ledger_dir)
    state = None
    for row in outcomes:
        if row.get("attempt_id") == attempt_id:
            state = str(row.get("state") or state)
    return state


def pending_reconciliation(ledger_dir: str | Path) -> list[dict[str, Any]]:
    """Intent rows whose latest state is not CONFIRMED and not a pre-submit failure."""
    intents, outcomes = read_ledger(ledger_dir)
    latest: dict[str, str] = {}
    for row in outcomes:
        aid = str(row.get("attempt_id") or "")
        if aid:
            latest[aid] = str(row.get("state") or "")
    pending: list[dict[str, Any]] = []
    for row in intents:
        aid = str(row.get("attempt_id") or "")
        state = latest.get(aid)
        if state in (CONFIRMED, FAILED_BEFORE_SUBMIT, VALIDATION_FAILED):
            continue
        pending.append({**row, "state": state or SUBMISSION_UNKNOWN})
    return pending
