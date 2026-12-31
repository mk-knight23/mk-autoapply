"""Workable ATS form driver."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError, Page

from core.common.lifecycle import paused_before_submit
from core.common.browser import goto_with_retry
from core.common import eligibility, evidence
from core.common.form_filler import (
    dismiss_cookie_banner,
    fill_form_fields,
    find_visible_submit_button,
    first_empty_required,
    is_expired_posting,
    is_visible_captcha,
)
from core.common.lifecycle import capture_submission_baseline, extract_visible_validation_error, verify_post_submit_outcome

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(application has been submitted|application submitted|your application has been received|thank you for applying|your application was sent|received your application|we've received your application|thanks for applying)",
    re.I,
)
_WORKABLE_SUBMIT_SELECTORS = (
    'button[type="submit"][data-ui="apply-button"]',
    'button[type="submit"]:has-text("Submit application")',
    'button:has-text("Submit application")',
)


def _extract_company_from_url(job_url: str) -> str:
    parts = [p for p in urlparse(job_url).path.split("/") if p]
    return parts[0].replace("-", " ").title() if parts else ""


def _fill_workable_core_fields(page: Page, profile: dict[str, Any]) -> None:
    """Fill Workable canonical named inputs when present and blank."""
    pairs = [
        ('input[name="firstname"]', str(profile.get("firstName") or "").strip()),
        ('input[name="lastname"]', str(profile.get("lastName") or "").strip()),
        ('input[name="email"]', str(profile.get("email") or "").strip()),
        ('input[name="headline"]', str(profile.get("headline") or "").strip()),
        ('input[name="phone"], input[type="tel"]', str(profile.get("phone") or "").strip()),
    ]
    for selector, value in pairs:
        if not value:
            continue
        loc = page.locator(selector).first
        try:
            if loc.count() and loc.is_visible() and not (loc.input_value() or "").strip():
                loc.fill(value)
        except PlaywrightError:
            pass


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
    """Navigate to a Workable application form, fill fields, and submit if send=True."""
    from urllib.parse import urlsplit, urlunsplit

    target_url = job_url.strip()
    if "/j/" in target_url:
        parts = urlsplit(target_url)
        path = parts.path or ""
        if not path.rstrip("/").endswith("/apply"):
            target_url = urlunsplit((parts.scheme, parts.netloc, f"{path.rstrip('/')}/apply/", parts.query, parts.fragment))

    goto_with_retry(page, target_url)
    try:
        page.wait_for_selector('input[name="firstname"], button[data-ui="apply-button"], a[data-ui="overview-apply-now"]', timeout=5000)
    except Exception:
        pass
    page.wait_for_timeout(800)

    if is_expired_posting(page):
        return {"status": "skipped", "reason": "expired_posting", "url": job_url, "filled": 0}

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}

    _elig = eligibility.scan_page(page, job_url=job_url, company=company or "", title=job_title or "")
    if eligibility.should_skip(_elig):
        return {"status": "skipped", "reason": f"ineligible_eligibility: {_elig.get('verdict')}", "url": job_url, "filled": 0}

    apply_btn = page.locator(
        'a[data-ui="overview-apply-now"], button:has-text("Apply for this job"), '
        'button:has-text("Apply now"), a:has-text("Apply now"), a[href*="/apply"]'
    ).first
    if find_visible_submit_button(page, _WORKABLE_SUBMIT_SELECTORS) is None and apply_btn.count() and apply_btn.is_visible():
        apply_btn.click()
        page.wait_for_timeout(1200)

    comp = company or _extract_company_from_url(job_url)
    title = job_title
    if not title:
        try:
            h1 = page.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except PlaywrightError:
            pass

    _fill_workable_core_fields(page, profile)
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
    if not ok:
        return {"status": "skipped", "reason": skip_reason or "form_incomplete", "url": job_url, "filled": filled}

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url, "filled": filled}

    empty_required = first_empty_required(page)
    if empty_required:
        return {"status": "skipped", "reason": f"required_field_empty: {empty_required}"[:200], "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(page, _WORKABLE_SUBMIT_SELECTORS)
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
        logger.warning("Workable submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "workable_no_confirmation", "url": job_url, "filled": filled}

    status, reason = verify_post_submit_outcome(
        page,
        page,
        baseline,
        platform="workable",
        confirm_re=_CONFIRM_RE,
        confirm_path_suffixes=("/confirmation", "/thanks", "/submitted", "/success"),
        poll_attempts=4,
        poll_interval_ms=900,
    )
    if status == "submission_unknown":
        err = extract_visible_validation_error(page)
        if err:
            return {"status": "failed", "reason": f"workable_validation: {err}", "url": job_url, "filled": filled}
        try:
            ui_ok = page.locator('[data-ui="application-success"], [data-ui="thank-you"]').first
            if ui_ok.count() and ui_ok.is_visible():
                status, reason = "submitted", "workable_submitted"
        except PlaywrightError:
            pass
    if status == "submitted":
        evidence.save_submission_evidence(page, job_url, "workable", "workable_submitted")
    return {"status": status, "reason": reason, "url": job_url, "filled": filled}
