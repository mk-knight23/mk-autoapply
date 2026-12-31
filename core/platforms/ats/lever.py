"""Lever ATS form driver."""

from __future__ import annotations

import logging
import re
from pathlib import Path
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
from core.common.lifecycle import capture_submission_baseline, verify_post_submit_outcome
from core.common.resumes import select_resume_for_job
from core.profile.payload import build_payload

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(application submitted|thank you for applying|thanks for submitting|we've received your application|received your application)",
    re.I,
)
_LEVER_SUBMIT_SELECTORS = (
    "#btn-submit",
    'button.postings-btn:has-text("SUBMIT APPLICATION")',
    'button:has-text("Submit application")',
    'button:has-text("Submit Application")',
)


def _extract_company_from_url(job_url: str) -> str:
    parts = [p for p in urlparse(job_url).path.split("/") if p]
    return parts[0].replace("-", " ").title() if parts else ""


def _fill_lever_location(page: Page, value: str) -> None:
    """Type Lever's location query and pick the first autocomplete suggestion if blank."""
    if not value:
        return
    loc = page.locator('input[name="location"]').first
    try:
        if not (loc.count() and loc.is_visible()) or (loc.input_value() or "").strip():
            return
        loc.click()
        page.keyboard.type(value, delay=25)
        sug = page.locator(
            '.dropdown-results .dropdown-location:visible, .dropdown-results a:visible, .dropdown-container a:visible'
        ).first
        for _ in range(4):
            if sug.count():
                sug.click()
                break
            page.wait_for_timeout(300)
    except Exception:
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
    """Open a Lever job URL, fill the application form, and optionally submit."""
    from urllib.parse import urlsplit, urlunsplit

    target_url = job_url.strip()
    if "jobs.lever.co" in target_url:
        parts = urlsplit(target_url)
        path = parts.path or ""
        if not path.rstrip("/").endswith("/apply"):
            target_url = urlunsplit((parts.scheme, parts.netloc, f"{path.rstrip('/')}/apply", parts.query, parts.fragment))

    goto_with_retry(page, target_url)
    try:
        page.wait_for_selector('#btn-submit, input[name="name"], a.postings-btn', timeout=5000)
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

    apply_link = page.locator('a.postings-btn:has-text("Apply for this job"), a[href$="/apply"]').first
    if find_visible_submit_button(page, _LEVER_SUBMIT_SELECTORS) is None and apply_link.count() and apply_link.is_visible():
        apply_link.click()
        page.wait_for_timeout(1200)

    comp = company or _extract_company_from_url(job_url)
    title = job_title
    if not title:
        try:
            h2 = page.locator("h2").first
            if h2.count():
                title = (h2.inner_text() or "").strip()
        except Exception:
            pass

    resume_path = select_resume_for_job(title, profile)
    file_input = page.locator('input[type="file"]').first
    if resume_path and Path(resume_path).exists() and file_input.count():
        try:
            file_input.set_input_files(str(Path(resume_path).resolve()))
            page.wait_for_timeout(1200)
        except (PlaywrightError, OSError) as exc:
            logger.warning("Lever resume upload failed (%s)", type(exc).__name__)
            return {"status": "failed", "reason": "resume_upload_failed", "url": job_url}

    full_name = str(profile.get("fullName") or f"{profile.get('firstName', '')} {profile.get('lastName', '')}").strip()
    location_val = str(build_payload(profile).get("location") or "").strip()
    field_map = {
        'input[name="name"]': full_name,
        'input[name="email"]': str(profile.get("email") or ""),
        'input[name="phone"]': str(profile.get("phone") or ""),
        'input[name="org"]': str(profile.get("currentCompany") or ""),
        'input[name="urls[LinkedIn]"]': str(profile.get("linkedin") or ""),
        'input[name="urls[GitHub]"]': str(profile.get("github") or ""),
        'input[name="urls[Portfolio]"]': str(profile.get("website") or ""),
    }
    for selector, value in field_map.items():
        if not value:
            continue
        loc = page.locator(selector).first
        try:
            if loc.count() and loc.is_visible() and not (loc.input_value() or "").strip():
                loc.fill(value)
        except Exception:
            pass
    _fill_lever_location(page, location_val)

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

    # Re-apply location once if Lever's async resume parse cleared it after typing.
    _fill_lever_location(page, location_val)

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url, "filled": filled}

    empty_required = first_empty_required(page)
    if empty_required:
        return {"status": "skipped", "reason": f"required_field_empty: {empty_required}"[:200], "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(page, _LEVER_SUBMIT_SELECTORS)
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
        logger.warning("Lever submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "lever_no_confirmation", "url": job_url, "filled": filled}

    status, reason = verify_post_submit_outcome(
        page,
        page,
        baseline,
        platform="lever",
        confirm_re=_CONFIRM_RE,
        confirm_path_suffixes=("/thanks", "/confirmation", "/submitted", "/application-submitted"),
        poll_attempts=10,
        poll_interval_ms=1000,
    )
    if status == "submitted":
        evidence.save_submission_evidence(page, job_url, "lever", "lever_submitted")
    return {"status": status, "reason": reason, "url": job_url, "filled": filled}
