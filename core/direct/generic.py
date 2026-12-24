"""Generic application-form handler for unknown company career sites.

Best-effort only: fill the visible form with the shared form-filling engine, then submit
when ``send`` is True and a submit button + confirmation are found. It never bypasses
CAPTCHAs or logins; anything it cannot fill safely returns ``needs_review`` instead of
guessing.
"""

from __future__ import annotations

import re
from typing import Any

from core.common.form_filler import (
    dismiss_cookie_banner,
    fill_form_fields,
    find_visible_submit_button,
    is_visible_captcha,
)
from core.common.lifecycle import capture_submission_baseline

_SUBMIT_SELECTORS = (
    'button[type="submit"]:has-text("Submit application")',
    'button[type="submit"]:has-text("Submit Application")',
    'button:has-text("Submit application")',
    'button:has-text("Submit Application")',
    'button[type="submit"]:has-text("Apply")',
    'button:has-text("Send application")',
    'button[type="submit"]',
    'button:has-text("Submit")',
    'button:has-text("Apply for this job")',
    'button:has-text("Apply now")',
)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|application (?:has been )?(?:received|submitted)|your application was submitted|"
    r"thanks for applying|we have received your application|application complete|application submitted)",
    re.I,
)


def is_confirmation_text(text: str) -> bool:
    return bool(_CONFIRM_RE.search(text or ""))


def apply_generic_form(
    page: Any,
    job_url: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str | None = "logs/unknown_questions.json",
    company: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Public entry point: run the generic form and release tab submission protection."""
    result = _apply_generic_form_impl(page, job_url, answer_bank, profile, send=send,
                                      answers_path=answers_path, company=company, title=title)
    try:
        from core.common.lifecycle import resolve_submission_tab

        resolve_submission_tab(page, status=str((result or {}).get("status") or ""),
                               reason=str((result or {}).get("reason") or ""))
    except Exception:  # noqa: BLE001
        pass
    return result


def _apply_generic_form_impl(
    page: Any,
    job_url: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str | None = "logs/unknown_questions.json",
    company: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Open a career-page form, fill it with shared rules, and optionally submit."""
    try:
        page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
    except Exception as exc:
        return {"status": "failed", "reason": f"navigation_error: {str(exc).splitlines()[0][:140]}", "application_id": "", "url": job_url}

    if is_visible_captcha(page):
        return {"status": "skipped", "reason": "blocked_captcha", "application_id": "", "url": job_url}

    dismiss_cookie_banner(page)
    try:
        ok, _filled, skip_reason = fill_form_fields(
            page,
            page,
            answer_bank,
            dict(profile or {}),
            answers_path=answers_path,
            job_title=title,
            company=company,
            require_all_required=True,
        )
    except Exception as exc:
        return {"status": "failed", "reason": f"form_fill_error: {str(exc).splitlines()[0][:140]}", "application_id": "", "url": job_url}

    if not ok:
        reason = skip_reason or "unanswered_required_question"
        if reason.startswith("unanswered_required_question") or reason.startswith("required_field_empty"):
            return {"status": "needs_review", "reason": reason, "application_id": "", "url": job_url}
        return {"status": "skipped", "reason": reason, "application_id": "", "url": job_url}

    submit_btn = find_visible_submit_button(page, _SUBMIT_SELECTORS)
    if submit_btn is None:
        return {"status": "skipped", "reason": "no_submit_button", "application_id": "", "url": job_url}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "application_id": "", "url": job_url}

    baseline = capture_submission_baseline(page, page, confirm_re=_CONFIRM_RE)
    if not baseline.baseline_available:
        return {"status": "needs_review", "reason": "confirmation_baseline_unavailable", "application_id": "", "url": job_url}

    try:
        submit_btn.scroll_into_view_if_needed()
        submit_btn.click(timeout=5000)
        page.wait_for_timeout(2000)
    except Exception as exc:
        return {"status": "failed", "reason": f"submit_click_error: {str(exc).splitlines()[0][:140]}", "application_id": "", "url": job_url}

    try:
        body = (page.evaluate("() => document.body ? document.body.innerText.slice(0, 6000) : ''") or "")
    except Exception:
        body = ""
    new_receipts = {m.casefold() for m in _CONFIRM_RE.findall(body)} - baseline.previous_matches
    cur_path = (str(getattr(page, "url", "") or "")).split("?", 1)[0].rstrip("/").lower()
    path_confirmed = bool(
        cur_path
        and cur_path != baseline.old_path
        and any(tok in cur_path for tok in ("/thank", "/confirm", "/submitted"))
    )
    if new_receipts or path_confirmed:
        return {"status": "submitted", "reason": "", "application_id": "", "url": job_url, "confirmation": body.strip()[:200]}
    if is_visible_captcha(page):
        return {"status": "skipped", "reason": "captcha_after_submit", "application_id": "", "url": job_url}
    if re.search(r"(required|please fill|invalid|error)", body, re.I):
        return {"status": "needs_review", "reason": "form_validation_after_submit", "application_id": "", "url": job_url}
    return {"status": "needs_review", "reason": "submission_unverified", "application_id": "", "url": job_url}
