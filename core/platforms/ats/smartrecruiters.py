"""SmartRecruiters ATS application form driver."""

from __future__ import annotations

import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError, Page

from core.common.lifecycle import paused_before_submit
from core.common import eligibility, evidence
from core.common.browser import goto_with_retry
from core.common.form_filler import (
    dismiss_cookie_banner,
    fill_form_fields,
    find_visible_submit_button,
    first_empty_required,
    is_expired_posting,
    is_visible_captcha,
    safe_fill_text,
)
from core.common.lifecycle import (
    capture_submission_baseline,
    extract_visible_validation_error,
    verify_post_submit_outcome,
)

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|application (?:has been )?(?:received|submitted)|your application (?:was|has been) sent|we have received your application|thanks for applying)",
    re.I,
)
_SMARTRECRUITERS_SUBMIT_SELECTORS = (
    'button[data-test="submit-application"]',
    'oc-button[data-test*="submit"], spl-button[data-test*="submit"]',
    'oc-button:has-text("Submit"), spl-button:has-text("Submit")',
    'button[type="submit"]:has-text("Submit")',
    'button:has-text("Submit application")',
    'input[type="submit"]',
)


def _normalize_smartrecruiters_url(job_url: str) -> str:
    """Convert SmartRecruiters public JSON API URLs into the interactive web posting URL."""
    m = re.match(r"^https?://api\.smartrecruiters\.com/v1/companies/([^/]+)/postings/([^/?#]+)", (job_url or "").strip(), re.I)
    if m:
        return f"https://jobs.smartrecruiters.com/{m.group(1)}/{m.group(2)}"
    return (job_url or "").strip()


def _extract_company_from_url(job_url: str) -> str:
    """Derive employer slug from a SmartRecruiters posting URL."""
    parsed = urlparse(job_url or "")
    host = (parsed.hostname or "").lower()
    if host.endswith("smartrecruiters.com"):
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            return parts[0].replace("-", " ").title()
    return ""


def _fill_smartrecruiters_core_fields(page: Page, profile: dict[str, Any]) -> None:
    """Populate standard SmartRecruiters candidate fields strictly from candidate profile."""
    pairs = [
        ('input[name="firstName"], input[name*="first_name"], input#first-name-input', str(profile.get("firstName") or "").strip()),
        ('input[name="lastName"], input[name*="last_name"], input#last-name-input', str(profile.get("lastName") or "").strip()),
        ('input[name="email"], input[type="email"]', str(profile.get("email") or "").strip()),
        ('input#confirm-email-input', str(profile.get("email") or "").strip()),
        ('input[name="phoneNumber"], input[name*="phone"], input[type="tel"], input#spl-form-element_5', str(profile.get("phone") or "").strip()),
        ('input[name="city"], input[name="location"], input#spl-form-element_10', str(profile.get("city") or "").strip()),
        ('input#linkedin-input', str(profile.get("linkedin") or "").strip()),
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


def _upload_smartrecruiters_resume(page: Page, profile: dict[str, Any], job_title: str = "") -> bool:
    """Attach the selected resume PDF to the Easy-Apply dropzone (the last file input).

    oneclick-ui renders a photo/avatar dropzone first and the Resume dropzone after the
    profile links; both are hidden <input type=file>. Without the resume the wizard's
    Resume step stays required and Next never advances.
    """
    try:
        from core.common.resumes import select_resume_for_job

        resume_path = select_resume_for_job(job_title, profile)
    except Exception:
        resume_path = ""
    if not resume_path:
        variants = profile.get("resumeVariants") or {}
        resume_path = str(variants.get("primary") or "")
    if not resume_path or not os.path.exists(resume_path):
        return False
    try:
        inputs = page.locator('input[type="file"]')
        if inputs.count() == 0:
            return False
        target = inputs.nth(inputs.count() - 1)
        if target.evaluate("el => Boolean(el.files && el.files.length)"):
            return True
        target.set_input_files(os.path.abspath(resume_path), timeout=10000)
        page.wait_for_timeout(1200)
        return True
    except (PlaywrightError, OSError):
        return False


def _advance_smartrecruiters_wizard(page: Page, answer_bank: dict[str, str], profile: dict[str, Any],
                                    answers_path: str, title: str, comp: str, filled: int):
    """Click through the Easy-Apply wizard (Personal info -> Experience -> ... -> Submit).

    Returns (filled, ok, skip_reason). Stops before any button labelled submit/send; the
    caller still owns the final submit. Custom elements are clicked via JS because
    Playwright actionability hangs on oc-button/spl-button wrappers.
    """
    for _step in range(6):
        if find_visible_submit_button(page, _SMARTRECRUITERS_SUBMIT_SELECTORS) is not None:
            break
        nxt = page.locator('oc-button[data-test="footer-next"], spl-button[data-test="footer-next"]').first
        if not (nxt.count() and nxt.is_visible()):
            break
        try:
            inner_chk = nxt.locator("button").first
            if (nxt.get_attribute("aria-disabled") == "true") or (
                inner_chk.count() and (inner_chk.is_disabled() or inner_chk.get_attribute("aria-disabled") == "true")
            ):
                break
        except PlaywrightError:
            pass
        label = (nxt.inner_text() or "").strip().lower()
        if any(tok in label for tok in ("submit", "send application", "apply now")):
            break
        if first_empty_required(page):
            break
        try:
            inner = nxt.locator("button").first
            if inner.count():
                inner.evaluate("el => el.click()")
            else:
                nxt.evaluate("el => el.click()")
        except PlaywrightError:
            break
        page.wait_for_timeout(1500)
        ok2, filled2, skip2 = fill_form_fields(
            page, page, answer_bank, profile,
            answers_path=answers_path, job_title=title, company=comp, require_all_required=False,
        )
        filled += filled2
        if not ok2:
            return filled, False, skip2 or "form_incomplete"
        _upload_smartrecruiters_resume(page, profile, title)
    return filled, True, ""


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
    """Navigate to a SmartRecruiters application page, fill fields, and submit if send=True."""
    try:
        page.set_default_timeout(6000)
    except Exception:
        pass
    target_url = _normalize_smartrecruiters_url(job_url)
    goto_with_retry(page, target_url)
    try:
        page.wait_for_selector(
            'form, input[name="firstName"], #st-apply, a[href*="oneclick-ui"], a[data-test="apply-button"], oc-button[data-test="footer-next"]',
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

    if find_visible_submit_button(page, _SMARTRECRUITERS_SUBMIT_SELECTORS) is None:
        from urllib.parse import urljoin

        apply_cta = page.locator(
            '#st-apply, a[href*="oneclick-ui"], a[href*="smartr.me"], a[data-test="apply-button"], a[href*="/application"]'
        ).first
        if apply_cta.count() and apply_cta.is_visible():
            try:
                cta_href = (apply_cta.get_attribute("href") or "").strip()
                if cta_href and not cta_href.startswith("#"):
                    dest = urljoin(target_url, cta_href)
                    goto_with_retry(page, dest)
                else:
                    apply_cta.click(timeout=5000)
                try:
                    page.wait_for_selector(
                        'input[name="firstName"], input[type="email"], oc-button, spl-button, button[type="submit"]',
                        timeout=8000,
                    )
                except PlaywrightError:
                    pass
                page.wait_for_timeout(1200)
            except PlaywrightError:
                pass
        else:
            interested = page.get_by_role("link", name=re.compile("interested|apply", re.I)).first
            try:
                if interested.count() and interested.is_visible():
                    cta_href = (interested.get_attribute("href") or "").strip()
                    if cta_href and not cta_href.startswith("#"):
                        goto_with_retry(page, urljoin(target_url, cta_href))
                    else:
                        interested.click(timeout=5000)
                    page.wait_for_timeout(2000)
            except PlaywrightError:
                pass

    comp = company or _extract_company_from_url(target_url)
    title = job_title
    if not title:
        try:
            h1 = page.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except PlaywrightError:
            pass

    _fill_smartrecruiters_core_fields(page, profile)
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

    if find_visible_submit_button(page, _SMARTRECRUITERS_SUBMIT_SELECTORS) is None:
        # Close any open dropdown or unsaved inline resume-parsed Education/Experience editor
        # (e.g., Diploma lacking institution dates) that silently blocks SmartRecruiters' Next button.
        try:
            page.keyboard.press("Escape")
        except PlaywrightError:
            pass
        for cancel_sel in ('oc-button[data-test="education-cancel"]', 'oc-button[data-test="experience-cancel"]'):
            try:
                cbs = page.locator(cancel_sel)
                for _i in range(min(cbs.count(), 8)):
                    cb = cbs.nth(0)
                    if not (cb.count() and cb.is_visible()):
                        break
                    inner = cb.locator("button").first
                    if inner.count():
                        inner.evaluate("el => el.click()")
                    else:
                        cb.evaluate("el => el.click()")
                    page.wait_for_timeout(250)
            except PlaywrightError:
                pass
        _upload_smartrecruiters_resume(page, profile, title)
        filled, ok2, skip2 = _advance_smartrecruiters_wizard(
            page, answer_bank, profile, answers_path, title, comp, filled
        )
        if not ok2:
            return {"status": "skipped", "reason": skip2 or "form_incomplete", "url": job_url, "filled": filled}

    empty_required = first_empty_required(page)
    if empty_required:
        return {"status": "skipped", "reason": f"required_field_empty: {empty_required}"[:200], "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(page, _SMARTRECRUITERS_SUBMIT_SELECTORS)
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
        submit_btn.click(timeout=5000)
    except PlaywrightError as exc:
        logger.warning("SmartRecruiters submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "smartrecruiters_no_confirmation", "url": job_url, "filled": filled}

    status, reason = verify_post_submit_outcome(
        page,
        page,
        baseline,
        platform="smartrecruiters",
        confirm_re=_CONFIRM_RE,
        confirm_path_suffixes=("/confirmation", "/thank-you", "/submitted", "/application-sent"),
        poll_attempts=4,
        poll_interval_ms=800,
    )
    if status == "submission_unknown":
        err = extract_visible_validation_error(page)
        if err:
            return {"status": "failed", "reason": f"smartrecruiters_validation: {err}", "url": job_url, "filled": filled}
    if status == "submitted":
        evidence.save_submission_evidence(page, job_url, "smartrecruiters", "smartrecruiters_submitted")
    return {"status": status, "reason": reason, "url": job_url, "filled": filled}
