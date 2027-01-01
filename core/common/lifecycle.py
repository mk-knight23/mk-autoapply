"""Application lifecycle state machine and shared post-submit confirmation verification."""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from core.common.form_filler import is_visible_captcha

logger = logging.getLogger(__name__)

# Verification ledger wiring (P3). Off by default: writes logs/verification/{intents,outcomes}.jsonl
# only when explicitly enabled; never changes control flow or the returned (status, reason).
VERIFICATION_LEDGER_ENV = "MK_VERIFICATION_LEDGER"
VERIFICATION_DIR_ENV = "MK_VERIFICATION_DIR"
DEFAULT_VERIFICATION_DIR = "logs/verification"


def verification_ledger_enabled() -> bool:
    return os.environ.get(VERIFICATION_LEDGER_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def verification_dir() -> str:
    return os.environ.get(VERIFICATION_DIR_ENV) or DEFAULT_VERIFICATION_DIR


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
    r"your application was sent|thanks for submitting|you(?:'ve| have) applied to|"
    r"thanks for taking the time to apply|taking the time to apply to)",
    re.I,
)

DEFAULT_VERIFICATION_RE = re.compile(
    r"(verification code|security code|enter the code|check your email for a code)",
    re.I,
)


def _site_key(origin: str) -> str:
    """Host identity for redirect comparison: case-insensitive, port-less, ``www.`` ignored."""
    try:
        host = (urlsplit(origin).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""
    return host[4:] if host.startswith("www.") else host


def _same_site(a: str, b: str) -> bool:
    """True for the same host or a parent/subdomain hop (jobs.acme.com -> acme.com)."""
    if not a or not b:
        return False
    if a == b:
        return True
    return a.endswith("." + b) or b.endswith("." + a)


def receipt_blocker(text: str) -> str:
    """A conflicting post-click response requires reconciliation, never automatic replay."""
    if re.search(r"already applied|already submitted an application|duplicate application\b", text, re.I):
        return "duplicate_response"
    if re.search(r"(?:job|position|posting) (?:is |has been )?(?:no longer available|closed|filled)|no longer accepting applications", text, re.I):
        return "posting_closed"
    if re.search(r"problem with the network connection|network error|connection (?:lost|interrupted)", text, re.I):
        return "network_interruption"
    return ""


@dataclass
class SubmissionBaseline:
    """Pre-submit page snapshot used to distinguish new confirmation evidence from stale text."""

    old_path: str
    previous_matches: set[str] = field(default_factory=set)
    baseline_available: bool = True
    attempt_id: str = ""  # verification-ledger intent id when MK_VERIFICATION_LEDGER=1
    origin: str = ""


def _tab_manager_for_page(page: Any):
    """Best-effort TabManager lookup for the page's working root (never raises)."""
    try:
        import os as _os
        from core.browser.tab_manager import get_tab_manager

        return get_tab_manager(_os.environ.get("MK_TAB_STATE_ROOT") or _os.getcwd())
    except Exception:  # noqa: BLE001
        return None


def _tab_id_for(page: Any) -> str:
    """Registry tab id for a live page (window marker attribute or in-process map)."""
    try:
        tid = str(getattr(page, "_mk_tab_id", "") or "")
        if tid:
            return tid
        mgr = _tab_manager_for_page(page)
        if mgr is not None:
            return str(mgr._page_ids.get(id(page), "") or "")
    except Exception:  # noqa: BLE001
        pass
    return ""


def mark_submission_pending_for(page: Any) -> str:
    """Protect the tab (and dependent popups) before a final Submit click.

    Called from :func:`capture_submission_baseline`, which every submission path invokes
    immediately before clicking Submit. Never raises; returns the protected tab id or "".
    """
    try:
        tid = _tab_id_for(page)
        mgr = _tab_manager_for_page(page)
        if mgr is not None and tid:
            mgr.mark_submission_pending(tid)
            return tid
    except Exception:  # noqa: BLE001 - protection bookkeeping must never break submission
        pass
    return ""


def resolve_submission_tab(page: Any, *, status: str, reason: str = "") -> None:
    """Release or keep submission protection after the outcome is verified (never raises)."""
    try:
        tid = _tab_id_for(page)
        mgr = _tab_manager_for_page(page)
        if mgr is not None and tid:
            mgr.resolve_submission(tid, status=status, reason=reason)
    except Exception:  # noqa: BLE001
        pass


def paused_before_submit(page: Any) -> bool:
    """Recheck the live hold after filling, scrolling, and capturing the baseline."""
    from core.common.pause import is_paused

    if not is_paused():
        return False
    resolve_submission_tab(page, status="skipped", reason="paused_before_submit")
    return True


def _record_verification_intent(url: str) -> str:
    """Persist a pre-submit intent (flag-gated). Returns attempt_id or "" on any failure."""
    if not verification_ledger_enabled():
        return ""
    try:
        from core.verification import ledger as vledger

        intent = vledger.SubmissionIntent(url=url)
        vledger.record_intent(verification_dir(), intent)
        return intent.attempt_id
    except Exception:  # noqa: BLE001 - verification is additive; never break submission flow
        return ""


def _record_verification_outcome(baseline: SubmissionBaseline, page: Any, platform: str,
                                 status: str, reason: str) -> None:
    """Record the post-submit outcome in the verification ledger (flag-gated, never raises)."""
    if not verification_ledger_enabled() or not getattr(baseline, "attempt_id", ""):
        return
    try:
        from core.verification import ledger as vledger

        try:
            cur_url = str(getattr(page, "url", "") or "")
        except Exception:
            cur_url = ""
        intent = vledger.SubmissionIntent(attempt_id=baseline.attempt_id, url=cur_url, platform=str(platform or ""))
        evidence: list[Any] = []
        st = str(status or "").strip().lower()
        if st == "submitted":
            evidence.append(
                vledger.Evidence(
                    kind="confirmation_page",
                    captured_at=time.time(),
                    text=str(reason or "")[:500],
                    url=cur_url,
                    attempt_id=intent.attempt_id,
                    source="post_submit_verifier",
                )
            )
        decision = vledger.classify_outcome(
            intent,
            evidence,
            validation_failed=(st == "failed"),
            pre_submit_error="",
            explicit_rejection=False,
            reconciliation_attempted=False,
        )
        vledger.record_outcome(verification_dir(), decision)
    except Exception:  # noqa: BLE001 - verification is additive; never break submission flow
        return


def capture_submission_baseline(
    root: Any,
    page: Any,
    confirm_re: re.Pattern[str] = DEFAULT_CONFIRM_RE,
    timeout_ms: int = 2500,
) -> SubmissionBaseline:
    """Capture pre-submit URL path and confirmation phrases before clicking Submit."""
    try:
        from core.common.human_intervention import supervised_review_window

        supervised_review_window(page)
    except Exception:
        pass
    try:
        old_url = urlsplit(str(getattr(page, "url", "") or ""))
        old_path = old_url.path.rstrip("/").lower()
        origin = f"{old_url.scheme}://{old_url.netloc}".lower()
    except Exception:
        old_path = ""
        origin = ""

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
    baseline = SubmissionBaseline(old_path=old_path, previous_matches=previous, baseline_available=available, origin=origin)
    baseline.attempt_id = _record_verification_intent(str(getattr(page, "url", "") or ""))
    # Submission protection: mark the tab (and its popups) submission-pending so no watchdog,
    # cleanup or worker shutdown can close it while the Submit click is in flight.
    mark_submission_pending_for(page)
    return baseline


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


def finalize_submission_outcome(
    baseline: SubmissionBaseline | None,
    page: Any,
    *,
    platform: str,
    status: str,
    reason: str,
) -> None:
    """Record verification outcome and resolve submission-pending tab protection (never raises)."""
    if baseline is not None:
        _record_verification_outcome(baseline, page, platform, status, reason)
    resolve_submission_tab(page, status=status, reason=reason)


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
    """Shared post-submit verification entry point.

    Delegates to ``_verify_post_submit_outcome_impl`` (unchanged logic) and, when
    ``MK_VERIFICATION_LEDGER=1``, records the outcome in the verification ledger using the
    attempt id captured before the Submit click. Returns the identical ``(status, reason)``.
    """
    status, reason = _verify_post_submit_outcome_impl(
        root,
        page,
        baseline,
        platform=platform,
        confirm_re=confirm_re,
        confirm_path_suffixes=confirm_path_suffixes,
        verification_re=verification_re,
        poll_attempts=poll_attempts,
        poll_interval_ms=poll_interval_ms,
    )
    finalize_submission_outcome(baseline, page, platform=platform, status=status, reason=reason)
    return status, reason


def _verify_post_submit_outcome_impl(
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
            # The submit click landed, then the ATS asked the candidate to verify their
            # email. That is an unconfirmed outcome that only a human can finish (click the
            # link in the inbox): record it as uncertain — never as submitted, never re-sent.
            return "submission_unknown", f"{platform}_email_verification_required"

        try:
            current = urlsplit(str(getattr(page, "url", "") or ""))
            current_origin = f"{current.scheme}://{current.netloc}".lower()
            # A scheme or ``www.`` hop is the same site; any other host change is not
            # treated as a confirmation (the page could be a partner/ad/SSO hop).
            if baseline.origin and baseline.origin != current_origin \
                    and not _same_site(_site_key(baseline.origin), _site_key(current_origin)):
                return "submission_unknown", f"{platform}_redirect_requires_review"
            cur_path = current.path.rstrip("/").lower()
        except Exception:
            cur_path = ""

        path_confirmed = bool(
            cur_path
            and cur_path != baseline.old_path
            and cur_path.endswith(confirm_path_suffixes)
        )
        new_receipt = {m.casefold() for m in confirm_re.findall(body_text)} - baseline.previous_matches
        blocker = receipt_blocker(body_text)
        if blocker:
            return "submission_unknown", f"{platform}_{blocker}"
        if new_receipt or path_confirmed:
            error = extract_visible_validation_error(root, page)
            if error and not confirm_re.search(error):
                return "submission_unknown", f"{platform}_conflicting_validation"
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
