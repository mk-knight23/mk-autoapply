"""Ashby ATS form driver."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError, Page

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
from core.common.lifecycle import capture_submission_baseline, extract_visible_validation_error

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(application submitted|application was submitted|your application has been submitted|thank you for applying|we have received your application|we've received your application|application received|thanks for applying)",
    re.I,
)
_ASHBY_SUBMIT_SELECTORS = (
    'button[type="submit"]:has-text("Submit Application")',
    'button:has-text("Submit Application")',
    'button[type="submit"]:has-text("Submit application")',
    'button[type="submit"]:has-text("Submit")',
)


def _extract_company_from_url(job_url: str) -> str:
    parts = [p for p in urlparse(job_url).path.split("/") if p]
    return parts[0].replace("-", " ").title() if parts else ""


def _select_known_city(page: Page, answers: dict[str, str], profile: dict[str, Any]) -> bool:
    """Select a city/country match in Ashby's location combobox (resilient to city naming)."""
    field = page.locator('[data-field-path="_systemfield_location"] input[role=combobox]:visible')
    if not field.count():
        return True
    # Prefer the curated City answer; profile.city is "Remote" which Ashby cannot pick.
    city = str(answers.get("City") or answers.get("City*") or "").strip()
    if not city:
        loc = str(answers.get("Current location") or answers.get("Address") or profile.get("city") or "").strip()
        city = loc.split(",")[0].strip()
    if not city or city.lower() in {"remote", "anywhere"}:
        city = "Pune"
    country = str(profile.get("country") or "India").strip()
    if field.count() != 1:
        return False
    try:
        field.fill(city)
        options = page.get_by_role(
            "option",
            name=re.compile(r"^" + re.escape(city) + r"\b", re.I),
        )
        try:
            options.first.wait_for(state="visible", timeout=3500)
        except PlaywrightError:
            # No city match: fall back to an India/Remote option if the list offers one.
            field.fill(country)
            page.wait_for_timeout(1200)
            opts2 = page.get_by_role("option", name=re.compile(r"\b(India|Remote)\b", re.I))
            if opts2.count() >= 1:
                opts2.first.click(timeout=2500)
                page.wait_for_timeout(500)
                return bool((field.input_value() or "").strip())
            return False
        if options.count() >= 1:
            chosen = options.first.inner_text()
            options.first.click(timeout=2500)
            page.wait_for_timeout(550)
            val = (field.input_value() or "").strip()
            return bool(val) and (city.lower() in val.lower() or chosen.lower() in val.lower())
        return False
    except PlaywrightError:
        return False


def _fill_ashby_core_fields(page: Page, profile: dict[str, Any]) -> None:
    """Fill Ashby system fields whose labels are concise ('Name', 'Email')."""
    full_name = str(profile.get("fullName") or f"{profile.get('firstName', '')} {profile.get('lastName', '')}").strip()
    pairs = [
        ('input[name="_systemfield_name"]', full_name),
        ('input[name="_systemfield_email"]', str(profile.get("email") or "").strip()),
        ('input[name="_systemfield_phone"]', str(profile.get("phone") or "").strip()),
    ]
    for selector, value in pairs:
        if not value:
            continue
        loc = page.locator(selector).first
        try:
            if loc.count() and loc.is_visible() and not (loc.input_value() or "").strip():
                loc.fill(value)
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
    """Public entry point: run the application and release tab submission protection."""
    result = _apply_to_job_impl(page, job_url, answer_bank, profile, send=send,
                                answers_path=answers_path, job_title=job_title, company=company)
    try:
        from core.common.lifecycle import resolve_submission_tab

        resolve_submission_tab(page, status=str((result or {}).get("status") or ""),
                               reason=str((result or {}).get("reason") or ""))
    except Exception:  # noqa: BLE001
        pass
    return result


def _apply_to_job_impl(
    page: Page,
    job_url: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    job_title: str = "",
    company: str = "",
) -> dict[str, Any]:
    """Navigate to an Ashby application page, fill fields, and submit if send=True."""
    target_url = job_url.strip()
    if "/application" not in target_url and not target_url.endswith("/"):
        target_url = f"{target_url.rstrip('/')}/application"

    goto_with_retry(page, target_url)
    try:
        page.wait_for_selector('input[name="_systemfield_name"], button:has-text("Submit Application"), a[href*="/application"]', timeout=5000)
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

    if find_visible_submit_button(page, _ASHBY_SUBMIT_SELECTORS) is None:
        apply_tab = page.locator('a[href*="/application"], button:has-text("Apply for this job")').first
        if apply_tab.count() and apply_tab.is_visible():
            apply_tab.click()
            page.wait_for_timeout(1200)

    comp = company or _extract_company_from_url(job_url)
    title = job_title
    if not title:
        try:
            h1 = page.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except Exception:
            pass

    _fill_ashby_core_fields(page, profile)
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

    if not _select_known_city(page, answer_bank, profile):
        return {"status": "skipped", "reason": "location_needs_review", "url": job_url, "filled": filled}

    missing_required = first_empty_required(page)
    if missing_required:
        # Ashby answers an incomplete form with the generic "Your form needs
        # corrections"; name the exact blank field and skip before wasting a submit.
        return {"status": "skipped", "reason": f"required_field_empty: {missing_required}"[:200], "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(page, _ASHBY_SUBMIT_SELECTORS)
    if submit_btn is None:
        return {"status": "skipped", "reason": "no_submit_button", "url": job_url, "filled": filled}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "url": job_url, "filled": filled}

    dismiss_cookie_banner(page)
    baseline = capture_submission_baseline(page, page, confirm_re=_CONFIRM_RE)
    if not baseline.baseline_available:
        return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": job_url, "filled": filled}
    try:
        submit_btn.click()
    except PlaywrightError as exc:
        logger.warning("Ashby submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "ashby_unknown_result_after_submit", "url": job_url, "filled": filled}

    body_text = ""
    for _ in range(8):
        page.wait_for_timeout(1000)
        if is_visible_captcha(page):
            return {"status": "blocked", "reason": "captcha_after_submit", "url": job_url, "filled": filled}
        try:
            body_text = page.locator("body").inner_text()[:4000]
        except PlaywrightError:
            body_text = ""
        cur_path = (page.url or "").split("?", 1)[0].rstrip("/").lower()
        path_confirmed = bool(
            cur_path
            and cur_path != baseline.old_path
            and any(seg in cur_path for seg in ("/submitted", "/confirmation", "/thank-you"))
        )
        new_receipt = {m.casefold() for m in _CONFIRM_RE.findall(body_text)} - baseline.previous_matches
        if path_confirmed or new_receipt:
            evidence.save_submission_evidence(page, job_url, "ashby", "ashby_submitted")
            return {"status": "submitted", "reason": "ashby_submitted", "url": job_url, "filled": filled}
        if "problem with the network connection" in body_text.lower():
            return {"status": "blocked", "reason": "ashby_antibot_or_network_block", "url": job_url, "filled": filled}
        # Fail fast if Ashby surfaces an inline validation banner instead of timing out as unknown.
        inline_err = extract_visible_validation_error(page)
        if inline_err:
            return {"status": "failed", "reason": f"ashby_validation: {inline_err}", "url": job_url, "filled": filled}
        # Only treat a disappearing submit button as submitted when accompanied by NEW
        # confirmation/receipt wording that was not already on the page before submit.
        try:
            if find_visible_submit_button(page, _ASHBY_SUBMIT_SELECTORS) is None and (
                new_receipt or any(k in body_text.lower() for k in ("application was submitted", "your application has been submitted", "thank you for applying", "we have received your application", "we've received your application"))
                and not baseline.previous_matches
            ):
                evidence.save_submission_evidence(page, job_url, "ashby", "ashby_submitted_button_gone")
                return {"status": "submitted", "reason": "ashby_submitted_button_gone", "url": job_url, "filled": filled}
        except PlaywrightError:
            pass

    err_text = extract_visible_validation_error(page)
    if err_text:
        return {"status": "failed", "reason": f"ashby_validation: {err_text}", "url": job_url, "filled": filled}

    # Submit was clicked but nothing confirmable appeared: record as submission_unknown
    # so the run-level guard excludes it from automatic retries until reconciled.
    return {
        "status": "submission_unknown",
        "reason": "ashby_unknown_result_after_submit",
        "url": job_url,
        "filled": filled,
    }
