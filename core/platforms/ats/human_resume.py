"""Resume a human-intervened ATS application from the exact page state it was left in.

Called after the owner answers DONE for an intervention on a Greenhouse / Lever / Ashby
form. Nothing is re-entered or reloaded: the page is inspected as the human left it, the
blocker is verified gone, and only then is Submit clicked and the outcome verified.

Never submits while a required field is still empty and never retries an uncertain
submission — an uncertain result is returned so the caller can raise a new intervention.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from core.common.form_filler import (
    dismiss_cookie_banner,
    find_visible_submit_button,
    first_empty_required,
)
from core.common.lifecycle import capture_submission_baseline, verify_post_submit_outcome

logger = logging.getLogger(__name__)

_GENERIC_CONFIRM_RE = re.compile(
    r"(thank you for applying|application has been received|application (?:was |has been )?submitted|"
    r"thanks for applying|we have received your application|application received|successfully applied|"
    r"your application is on its way)",
    re.I,
)

_GENERIC_SUBMIT_SELECTORS = (
    "#submit_app",
    'button[type="submit"]',
    'input[type="submit"]',
    'button:has-text("Submit application")',
    'button:has-text("Submit Application")',
    'button:has-text("Submit")',
)


def _family_config(page: Any, family: str) -> tuple[Any, tuple[str, ...], re.Pattern[str], str]:
    """Return (root, submit_selectors, confirm_re, platform_label) for the page's ATS."""
    url = str(getattr(page, "url", "") or "").lower()
    fam = (family or "").lower()
    if "greenhouse" in url or fam == "greenhouse":
        from core.platforms.ats import greenhouse as gh

        return gh._resolve_greenhouse_root(page), tuple(gh._GH_SUBMIT_SELECTORS), gh._CONFIRM_RE, "greenhouse"
    if "lever.co" in url or fam == "lever":
        from core.platforms.ats import lever as lv

        return page, tuple(lv._LEVER_SUBMIT_SELECTORS), lv._CONFIRM_RE, "lever"
    if "ashbyhq.com" in url or fam == "ashby":
        from core.platforms.ats import ashby as ab

        return page, tuple(ab._ASHBY_SUBMIT_SELECTORS), ab._CONFIRM_RE, "ashby"
    if "workable.com" in url or fam == "workable":
        from core.platforms.ats import workable as wk

        return page, tuple(wk._WORKABLE_SUBMIT_SELECTORS), wk._CONFIRM_RE, "workable"
    if "smartrecruiters.com" in url or fam == "smartrecruiters":
        from core.platforms.ats import smartrecruiters as sr

        return page, tuple(sr._SMARTRECRUITERS_SUBMIT_SELECTORS), sr._CONFIRM_RE, "smartrecruiters"
    if "teamtailor.com" in url or fam == "teamtailor":
        from core.platforms.ats import teamtailor as tt

        return page, tuple(tt._TEAMTAILOR_SUBMIT_SELECTORS), tt._CONFIRM_RE, "teamtailor"
    return page, _GENERIC_SUBMIT_SELECTORS, _GENERIC_CONFIRM_RE, fam or "ats"


def inspect_current_form(page: Any, family: str = "") -> dict[str, Any]:
    """Read-only snapshot of the live form: blocker + whether Submit is available."""
    root, selectors, _confirm, label = _family_config(page, family)
    empty = ""
    try:
        empty = first_empty_required(root) or ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("first_empty_required failed: %s", type(exc).__name__)
    btn = None
    try:
        btn = find_visible_submit_button(root, selectors)
    except Exception:
        btn = None
    return {
        "platform": label,
        "url": str(getattr(page, "url", "") or ""),
        "empty_required": empty,
        "submit_available": btn is not None,
    }


def _already_confirmed(root: Any, confirm_re: re.Pattern[str]) -> bool:
    """True when the current page already shows a submission confirmation."""
    try:
        body = str(root.locator("body").inner_text(timeout=3000) or "")
    except Exception:
        return False
    return bool(confirm_re.search(body))


def resume_submission(page: Any, family: str = "", *, send: bool = True) -> dict[str, Any]:
    """Continue the application from the page the human left, verifying before submit.

    Returns the same shape as the ATS drivers:
      {"status": "submitted"|"submission_unknown"|"blocked"|"failed"|"dry_run", "reason": str, ...}
    """
    url = str(getattr(page, "url", "") or "")
    root, selectors, confirm_re, label = _family_config(page, family)
    if _already_confirmed(root, confirm_re) or _already_confirmed(root, _GENERIC_CONFIRM_RE):
        # The human submitted it manually (or an earlier click landed): record the
        # confirmation instead of clicking Submit a second time.
        try:
            from core.common.evidence import save_submission_evidence

            save_submission_evidence(page, url, label or "ats", f"{label or 'ats'}_submitted")
        except Exception:
            pass
        return {"status": "submitted", "reason": f"{label or 'ats'}_submitted", "url": url,
                "via": "human_resume"}
    state = inspect_current_form(page, family)
    if state["empty_required"]:
        return {"status": "blocked", "reason": f"required_field_empty: {state['empty_required']}"[:200],
                "url": url, "via": "human_resume"}
    if not state["submit_available"]:
        return {"status": "failed", "reason": "no_submit_button", "url": url, "via": "human_resume"}
    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "url": url, "via": "human_resume"}
    try:
        dismiss_cookie_banner(page)
    except Exception:
        pass
    btn = find_visible_submit_button(root, selectors)
    baseline = capture_submission_baseline(root, page, confirm_re=confirm_re)
    if not baseline.baseline_available:
        return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": url,
                "via": "human_resume"}
    if btn is None:
        return {"status": "failed", "reason": "no_submit_button", "url": url, "via": "human_resume"}
    from core.common.pause import is_paused
    if is_paused():
        return {"status": "blocked", "reason": "paused", "url": url, "via": "human_resume"}
    try:
        btn.click()
    except Exception as exc:  # noqa: BLE001
        logger.warning("human_resume submit click outcome unknown: %s", type(exc).__name__)
        return {"status": "submission_unknown", "reason": f"{label or 'ats'}_no_confirmation", "url": url,
                "via": "human_resume"}
    status, reason = verify_post_submit_outcome(root, page, baseline, platform=label or "ats",
                                                confirm_re=confirm_re)
    if status == "submitted":
        try:
            from core.common.evidence import save_submission_evidence

            save_submission_evidence(page, url, label or "ats", f"{label or 'ats'}_submitted")
        except Exception:
            pass
    return {"status": status, "reason": reason, "url": url, "via": "human_resume"}
