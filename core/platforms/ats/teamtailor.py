"""Teamtailor ATS application form driver."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError, Page

from core.common.lifecycle import paused_before_submit
from core.common import eligibility, evidence
from core.common.answers import record_unknown
from core.common.browser import goto_with_retry
from core.common.form_filler import (
    _option_matches,
    dismiss_cookie_banner,
    fill_form_fields,
    find_visible_submit_button,
    first_empty_required,
    is_expired_posting,
    is_visible_captcha,
    resolve_field_answer,
    safe_fill_text,
)
from core.common.lifecycle import (
    capture_submission_baseline,
    extract_visible_validation_error,
    verify_post_submit_outcome,
)

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|application (?:has been )?(?:received|submitted)|we have received your application|we've received your application|thanks for applying)",
    re.I,
)
_TEAMTAILOR_SUBMIT_SELECTORS = (
    'button[type="submit"]:has-text("Submit application")',
    'button[type="submit"]:has-text("Submit")',
    'button:has-text("Send application")',
    'input[type="submit"]',
)


def _extract_company_from_url(job_url: str) -> str:
    host = (urlparse(job_url).hostname or "").lower()
    if host.endswith(".teamtailor.com"):
        return host.split(".")[0].replace("-", " ").title()
    return ""


def _fill_teamtailor_core_fields(page: Page, profile: dict[str, Any]) -> None:
    """Populate standard Teamtailor candidate inputs when visible and blank."""
    full_name = str(profile.get("fullName") or f"{profile.get('firstName', '')} {profile.get('lastName', '')}").strip()
    pairs = [
        ('input[name*="first_name"]', str(profile.get("firstName") or "").strip()),
        ('input[name*="last_name"]', str(profile.get("lastName") or "").strip()),
        ('input[name="candidate[name]"]', full_name),
        ('input[name*="email"], input[type="email"]', str(profile.get("email") or "").strip()),
        ('input[name*="phone"], input[type="tel"]', str(profile.get("phone") or "").strip()),
    ]
    for selector, value in pairs:
        if not value:
            continue
        loc = page.locator(selector).first
        try:
            if loc.count() and loc.is_visible() and not (loc.input_value() or "").strip():
                safe_fill_text(loc, value, page)
        except PlaywrightError:
            pass


def _fill_teamtailor_dropdowns(
    page: Page,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    *,
    answers_path: str = "logs/unknown_questions.json",
    job_title: str = "",
    company: str = "",
) -> int:
    """Resolve and select Teamtailor Stimulus dropdowns backed by sr-only hiddenInput elements."""
    filled = 0
    hidden_inputs = page.locator('[data-common--dropdown-target="hiddenInput"]')
    for idx in range(hidden_inputs.count()):
        hi = hidden_inputs.nth(idx)
        try:
            if (hi.input_value() or "").strip():
                continue
            meta = hi.evaluate(
                """el => {
                  const wrap = el.closest('[data-controller]')?.parentElement?.parentElement || el.closest('[data-controller]')?.parentElement || el.parentElement;
                  const lbl = wrap?.querySelector('label, legend, p, span[class*="label"]');
                  const btn = (el.closest('[data-controller]') || wrap)?.querySelector('button[aria-haspopup="menu"], button[id^="trigger-dropdown-"], button');
                  return {label: (lbl?.innerText || '').trim(), btnId: btn?.id || ''};
                }"""
            ) or {}
        except PlaywrightError:
            continue
        label_text = str(meta.get("label") or "").strip()
        btn_id = str(meta.get("btnId") or "").strip()
        if not label_text or not btn_id:
            continue
        ans = resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title)
        if not ans:
            record_unknown(label_text, answer_bank, path=answers_path)
            continue
        btn = page.locator(f'[id="{btn_id}"]').first
        if not btn.count() or not btn.is_visible():
            continue
        try:
            btn.click(timeout=2000)
            page.wait_for_timeout(250)
            opts = page.locator('[role="menuitem"], [role="option"], [data-common--dropdown-target="option"]')
            ans_low = ans.strip().lower()
            for j in range(min(opts.count(), 40)):
                opt = opts.nth(j)
                if not opt.is_visible():
                    continue
                txt = (opt.inner_text() or "").strip()
                if txt and _option_matches(txt.lower(), ans_low):
                    opt.click(timeout=1500)
                    page.wait_for_timeout(150)
                    if (hi.input_value() or "").strip():
                        filled += 1
                    break
            else:
                page.keyboard.press("Escape")
        except PlaywrightError:
            pass
    return filled


def apply_to_job(
    page: Page,
    job_url: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    job_title: str = "",
    company: str = "",
) -> dict[str, Any]:
    """Navigate to a Teamtailor vacancy page, prepare/fill fields, and optionally submit."""
    target_url = job_url.strip()
    goto_with_retry(page, target_url)
    try:
        page.wait_for_selector(
            'form, button[type="submit"], a[href*="/applications/new"], a:has-text("Apply")',
            timeout=5000,
        )
    except PlaywrightError:
        pass
    page.wait_for_timeout(600)

    if is_expired_posting(page):
        return {"status": "skipped", "reason": "expired_posting", "url": job_url, "filled": 0}

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}

    _elig = eligibility.scan_page(page, job_url=job_url, company=company or "", title=job_title or "")
    if eligibility.should_skip(_elig):
        return {"status": "skipped", "reason": f"ineligible_eligibility: {_elig.get('verdict')}", "url": job_url, "filled": 0}

    if find_visible_submit_button(page, _TEAMTAILOR_SUBMIT_SELECTORS) is None:
        apply_link = page.locator('a[href*="/applications/new"], button:has-text("Apply"), a:has-text("Apply now")').first
        if apply_link.count() and apply_link.is_visible():
            try:
                apply_link.click()
                page.wait_for_timeout(1000)
            except PlaywrightError:
                pass

    comp = company or _extract_company_from_url(job_url)
    title = job_title
    if not title:
        try:
            h1 = page.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except PlaywrightError:
            pass

    _fill_teamtailor_core_fields(page, profile)
    ok, filled, skip_reason = fill_form_fields(
        page,
        page,
        answer_bank,
        profile,
        answers_path=answers_path,
        job_title=title,
        company=comp,
        require_all_required=False,
    )
    filled += _fill_teamtailor_dropdowns(
        page,
        answer_bank,
        profile,
        answers_path=answers_path,
        job_title=title,
        company=comp,
    )
    if not ok:
        return {"status": "skipped", "reason": skip_reason or "form_incomplete", "url": job_url, "filled": filled}

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url, "filled": filled}

    empty_required = first_empty_required(page)
    if empty_required:
        return {"status": "skipped", "reason": f"required_field_empty: {empty_required}"[:200], "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(page, _TEAMTAILOR_SUBMIT_SELECTORS)
    if submit_btn is None:
        return {"status": "skipped", "reason": "no_submit_button", "url": job_url, "filled": filled}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "url": job_url, "filled": filled}

    dismiss_cookie_banner(page)
    baseline = capture_submission_baseline(page, page, confirm_re=_CONFIRM_RE)
    if not baseline.baseline_available:
        return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": job_url, "filled": filled}

    try:
        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
        submit_btn.click()
    except PlaywrightError as exc:
        logger.warning("Teamtailor submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "teamtailor_no_confirmation", "url": job_url, "filled": filled}

    status, reason = verify_post_submit_outcome(
        page,
        page,
        baseline,
        platform="teamtailor",
        confirm_re=_CONFIRM_RE,
        confirm_path_suffixes=("/submitted", "/confirmation", "/thanks", "/thank-you"),
        poll_attempts=4,
        poll_interval_ms=800,
    )
    if status == "submission_unknown":
        err = extract_visible_validation_error(page)
        if err:
            return {"status": "failed", "reason": f"teamtailor_validation: {err}", "url": job_url, "filled": filled}
    if status == "submitted":
        evidence.save_submission_evidence(page, job_url, "teamtailor", "teamtailor_submitted")
    return {"status": status, "reason": reason, "url": job_url, "filled": filled}
