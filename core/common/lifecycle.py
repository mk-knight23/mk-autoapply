"""Application lifecycle state machine and shared post-submit confirmation verification."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from core.common.form_filler import is_visible_captcha

logger = logging.getLogger(__name__)


class ApplicationState(str, Enum):
    """Canonical lifecycle states for an application attempt."""

    DISCOVERED = "DISCOVERED"
    QUEUED = "QUEUED"
    PREPARING = "PREPARING"
    FILLING = "FILLING"
    READY = "READY"
    SUBMITTING = "SUBMITTING"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
    SKIPPED = "SKIPPED"
    DUPLICATE = "DUPLICATE"


LEDGER_TO_STATE: dict[str, ApplicationState] = {
    "submitted": ApplicationState.CONFIRMED,
    "dry_run": ApplicationState.READY,
    "ready": ApplicationState.READY,
    "failed": ApplicationState.FAILED,
    "blocked": ApplicationState.BLOCKED,
    "awaiting_submit": ApplicationState.NEEDS_REVIEW,
    "needs_review": ApplicationState.NEEDS_REVIEW,
    "submission_unknown": ApplicationState.SUBMISSION_UNKNOWN,
    "skipped": ApplicationState.SKIPPED,
}

AMBIGUOUS_REASON_MARKERS: tuple[str, ...] = (
    "captcha_after_submit",
    "no_confirmation",
    "unknown_result",
    "submission_unknown",
    "timeout_after_submit",
    "modal_incomplete_after_submit",
)

DEFAULT_CONFIRM_RE = re.compile(
    r"(thank you for applying|application has been received|your application was submitted|"
    r"your application has been submitted|thanks for applying|we have received your application|"
    r"we've received your application|received your application|application submitted|"
    r"your application was sent|thanks for submitting|you(?:'ve| have) applied to)",
    re.I,
)

DEFAULT_VERIFICATION_RE = re.compile(
    r"(verification code|security code|enter the code|check your email for a code)",
    re.I,
)


@dataclass
class SubmissionBaseline:
    """Pre-submit page snapshot used to distinguish new confirmation evidence from stale text."""

    old_path: str
    previous_matches: set[str] = field(default_factory=set)
    baseline_available: bool = True


def capture_submission_baseline(
    root: Any,
    page: Any,
    confirm_re: re.Pattern[str] = DEFAULT_CONFIRM_RE,
    timeout_ms: int = 2500,
) -> SubmissionBaseline:
    """Capture pre-submit URL path and confirmation phrases before clicking Submit."""
    try:
        old_path = urlsplit(str(getattr(page, "url", "") or "")).path.rstrip("/").lower()
    except Exception:
        old_path = ""

    body_text = ""
    available = True
    try:
        body_text = str(root.locator("body").inner_text(timeout=timeout_ms) or "")
    except (PlaywrightError, AttributeError):
        try:
            body_text = str(page.locator("body").inner_text(timeout=timeout_ms) or "")
        except (PlaywrightError, AttributeError):
            available = False

    previous = {m.casefold() for m in confirm_re.findall(body_text)} if body_text else set()
    return SubmissionBaseline(old_path=old_path, previous_matches=previous, baseline_available=available)


def extract_visible_validation_error(root: Any, page: Any | None = None) -> str:
    """Return the first visible validation/alert error line, or empty string."""
    for target in (root, page):
        if target is None:
            continue
        try:
            err_el = target.locator('[role="alert"]:visible, [class*="error" i]:visible, [aria-invalid="true"]:visible').first
            if err_el.count():
                raw = (err_el.inner_text(timeout=1000) or "").strip()
                if raw:
                    return raw.splitlines()[0][:100]
        except (PlaywrightError, AttributeError, IndexError):
            continue
    return ""


def verify_post_submit_outcome(
    root: Any,
    page: Any,
    baseline: SubmissionBaseline,
    *,
    platform: str,
    confirm_re: re.Pattern[str] = DEFAULT_CONFIRM_RE,
    confirm_path_suffixes: tuple[str, ...] = ("/confirmation", "/thanks", "/submitted", "/post-apply", "/application-submitted"),
    verification_re: re.Pattern[str] = DEFAULT_VERIFICATION_RE,
    poll_attempts: int = 4,
    poll_interval_ms: int = 1000,
) -> tuple[str, str]:
    """Poll after submit click and return (status, reason) using differential confirmation checks.

    Never counts pre-existing confirmation text, URL query parameters, or bare clicks as success.
    """
    for _ in range(max(1, poll_attempts)):
        try:
            page.wait_for_timeout(poll_interval_ms)
        except (PlaywrightError, AttributeError):
            break

        if is_visible_captcha(page):
            return "blocked", "captcha_after_submit"

        body_text = ""
        try:
            body_text = str(root.locator("body").inner_text(timeout=1500) or "")
        except (PlaywrightError, AttributeError):
            try:
                body_text = str(page.locator("body").inner_text(timeout=1500) or "")
            except (PlaywrightError, AttributeError):
                logger.debug("%s confirmation body unavailable during polling", platform)
                continue

        if verification_re.search(body_text):
            return "skipped", f"{platform}_email_verification_required"

        try:
            cur_path = urlsplit(str(getattr(page, "url", "") or "")).path.rstrip("/").lower()
        except Exception:
            cur_path = ""

        path_confirmed = bool(
            cur_path
            and cur_path != baseline.old_path
            and any(cur_path.endswith(sfx) or sfx in cur_path for sfx in confirm_path_suffixes)
        )
        new_receipt = {m.casefold() for m in confirm_re.findall(body_text)} - baseline.previous_matches
        if new_receipt or path_confirmed:
            return "submitted", f"{platform}_submitted"

    err_text = extract_visible_validation_error(root, page)
    if err_text:
        return "failed", f"{platform}_validation: {err_text}"
    return "submission_unknown", f"{platform}_no_confirmation"


def is_ambiguous_outcome(status: str, reason: str = "") -> bool:
    """True when an attempt may have landed and must not be retried automatically."""
    st = (status or "").strip().lower()
    rsn = (reason or "").strip().lower()
    if st in {"submission_unknown", "needs_review"}:
        return True
    return any(marker in rsn for marker in AMBIGUOUS_REASON_MARKERS)


def status_to_lifecycle(status: str, reason: str = "") -> ApplicationState:
    """Map a driver/ledger status+reason pair to the canonical ApplicationState."""
    st = (status or "").strip().lower()
    rsn = (reason or "").strip().lower()
    if "duplicate" in rsn or "already_applied" in rsn or "requisition_already_applied" in rsn:
        return ApplicationState.DUPLICATE
    if is_ambiguous_outcome(st, rsn):
        if "captcha_after_submit" in rsn:
            return ApplicationState.SUBMISSION_UNKNOWN
        return LEDGER_TO_STATE.get(st, ApplicationState.SUBMISSION_UNKNOWN)
    return LEDGER_TO_STATE.get(st, ApplicationState.FAILED)
