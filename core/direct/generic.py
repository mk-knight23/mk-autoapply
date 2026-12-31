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
    is_expired_posting,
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
    'button:text-is("Send")',
    'button[type="submit"]:has-text("Send")',
    'button[type="submit"]',
    'button:has-text("Submit")',
    'a:has-text("Submit application")',
    'a:has-text("Submit Application")',
    'input[type="submit"]',
)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|thank you for your application|thank you for your interest|"
    r"thanks for applying|thanks for your application|thanks for your interest|"
    r"application (?:has been |was )?(?:received|submitted|sent)|"
    r"your application (?:has been |was )?(?:received|submitted|sent)|"
    r"we(?:'ve| have)? received your application|we have received your application|"
    r"application complete|application submitted|successfully submitted|successfully applied|"
    r"we appreciate your interest)",
    re.I,
)


def _visible_validation_text(page: Any) -> str:
    """Text of visible validation/alert elements only (never the whole page body)."""
    try:
        txt = page.evaluate(
            """() => {
              const sel = '[role="alert"], [aria-invalid="true"], .error, .errors, '
                + '[class*="error-message"], [class*="field-error"], [class*="validation"], [id*="error"]';
              const out = [];
              for (const el of document.querySelectorAll(sel)) {
                const s = (el.innerText || '').trim();
                if (s && s.length < 300 && el.offsetParent !== null) out.push(s);
              }
              return out.slice(0, 5).join(' | ');
            }"""
        ) or ""
        return str(txt).strip()
    except Exception:
        return ""

# Career sites that hide the form behind an entry control ("Apply now", "I'm interested", ...).
_ENTRY_SELECTORS = (
    '[data-testid="header-tab-apply-button"]',
    '[data-cy="apply-button-nav"]',
    '[data-cy="apply-button"]',
    'button:has-text("Apply for This Job")',
    'a:has-text("Apply for This Job")',
    'button:has-text("Apply To Position")',
    'a:has-text("Apply To Position")',
    'a.apply-button',
    'button:has-text("Apply Manually")',
    'a:has-text("Apply Manually")',
    'button:has-text("I\'m interested")',
    'button:has-text("Apply now")',
    'a:has-text("Apply now")',
    'button:has-text("Apply for this job")',
    'a:has-text("Apply for this job")',
    'a[href*="/apply"]',
    'button:has-text("Apply")',
    'a:has-text("Apply")',
)

_EMBEDDED_ATS_FRAME_HINTS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workable.com",
    "smartrecruiters.com",
    "teamtailor.com",
    "bamboohr.com",
    "breezy.hr",
    "applytojob.com",
    "recruitee.com",
)


def is_confirmation_text(text: str) -> bool:
    return bool(_CONFIRM_RE.search(text or ""))


_ALREADY_APPLIED_MARKERS = (
    "you have already applied",
    "you've already applied",
    "you’ve already applied",
    "already applied to this job",
    "already applied for this job",
    "application already submitted",
)


def unavailable_posting_reason(page: Any) -> str:
    """Return a non-retryable reason for closed/removed/already-applied posting pages.

    Wellfound and HiringCafe hand off to employer pages; a dead or already-applied posting
    used to surface as a retryable ``no_submit_button``. Detecting it here keeps the result
    shape unchanged while letting the queue drop the dead link instead of re-trying it.
    """
    try:
        if is_expired_posting(page):
            return "expired_posting"
    except Exception:
        pass
    try:
        txt = (page.locator("body").first.inner_text(timeout=2000) or "")[:3000].lower()
    except Exception:
        txt = ""
    if txt and any(marker in txt for marker in _ALREADY_APPLIED_MARKERS):
        return "already_applied"
    return ""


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
        from urllib.parse import urljoin, urlsplit, urlunsplit

        _parts = urlsplit(job_url.strip())
        _host_low = (_parts.hostname or "").lower()
        if "recruitee.com" in _host_low and "/o/" in (_parts.path or "") and not (_parts.path or "").rstrip("/").endswith("/c/new"):
            job_url = urlunsplit((_parts.scheme, _parts.netloc, f"{_parts.path.rstrip('/')}/c/new", _parts.query, _parts.fragment))
        page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_selector(
                'form, input[type="email"], input[type="file"], button[type="submit"], '
                'button:has-text("Apply"), a:has-text("Apply"), iframe[src]',
                timeout=3500,
            )
        except Exception:
            pass
        page.wait_for_timeout(1200)
    except Exception as exc:
        return {"status": "failed", "reason": f"navigation_error: {str(exc).splitlines()[0][:140]}", "application_id": "", "url": job_url}

    if is_visible_captcha(page):
        return {"status": "skipped", "reason": "blocked_captcha", "application_id": "", "url": job_url}

    dismiss_cookie_banner(page)
    # Check for embedded ATS iframes (e.g. company career portals embedding Greenhouse/Lever/Ashby)
    # when top-level page does not already expose a submit button or form fields.
    try:
        if find_visible_submit_button(page, _SUBMIT_SELECTORS) is None and page.locator(
            'input[type="file"], input[name*="email" i], input[name*="name" i], textarea:visible'
        ).count() == 0:
            frames_loc = page.locator("iframe[src]")
            for fi in range(min(frames_loc.count(), 6)):
                fsrc = (frames_loc.nth(fi).get_attribute("src") or "").strip()
                if fsrc.startswith("http") and any(h in fsrc.lower() for h in _EMBEDDED_ATS_FRAME_HINTS):
                    page.goto(fsrc, wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1200)
                    break
    except Exception:
        pass
    # Some career sites (e.g. Zoho Recruit) keep the application form closed until an entry
    # control ("I'm interested" / "Apply now") is clicked. Open it before filling, but only
    # when no visible form inputs exist yet so a normal form is never disturbed.
    try:
        if find_visible_submit_button(page, _SUBMIT_SELECTORS) is None and page.locator(
            'input[type="file"]:visible, input[name*="email" i]:visible, input[name*="name" i]:visible, input[id*="name" i]:visible, textarea:visible'
        ).count() == 0:
            for sel in _ENTRY_SELECTORS:
                entry = page.locator(sel).first
                try:
                    if entry.count() and entry.is_visible():
                        _href = (entry.get_attribute("href") or "").strip()
                        if _href and not _href.startswith("#") and ("breezy.hr" in (page.url or "").lower() or "/apply" in _href.lower() or "/c/new" in _href.lower()):
                            page.goto(urljoin(page.url or job_url, _href), wait_until="domcontentloaded", timeout=30000)
                        else:
                            entry.click(timeout=4000)
                        page.wait_for_timeout(1500)
                        break
                except Exception:
                    continue
    except Exception:
        pass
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
        cur_u_low = str(getattr(page, "url", "") or "").lower()
        orig_u_low = str(job_url or "").lower()
        if (
            ("breezy.hr" in orig_u_low and "/p/" in orig_u_low and "/p/" not in cur_u_low)
            or ("bamboohr.com/careers/" in orig_u_low and cur_u_low.rstrip("/").endswith("/careers"))
        ):
            return {"status": "skipped", "reason": "expired_posting", "application_id": "", "url": job_url}
        unavailable = unavailable_posting_reason(page)
        if unavailable:
            return {"status": "skipped", "reason": unavailable, "application_id": "", "url": job_url}
        return {"status": "skipped", "reason": "no_submit_button", "application_id": "", "url": job_url}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "application_id": "", "url": job_url}

    baseline = capture_submission_baseline(page, page, confirm_re=_CONFIRM_RE)
    if not baseline.baseline_available:
        return {"status": "needs_review", "reason": "confirmation_baseline_unavailable", "application_id": "", "url": job_url}

    try:
        from core.common.lifecycle import paused_before_submit

        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "application_id": "", "url": job_url}
        submit_btn.scroll_into_view_if_needed()
        submit_btn.click(timeout=5000)
    except Exception as exc:
        return {"status": "submission_unknown", "reason": f"submit_click_error: {str(exc).splitlines()[0][:140]}", "application_id": "", "url": job_url}

    body = ""
    path_confirmed = False
    new_receipts: set[str] = set()
    for _ in range(7):
        try:
            page.wait_for_timeout(900)
        except Exception:
            break
        try:
            body = (page.evaluate("() => document.body ? document.body.innerText.slice(0, 6000) : ''") or "")
        except Exception:
            body = ""
        new_receipts = {m.casefold() for m in _CONFIRM_RE.findall(body)} - baseline.previous_matches
        cur_path = (str(getattr(page, "url", "") or "")).split("?", 1)[0].rstrip("/").lower()
        path_confirmed = bool(
            cur_path
            and cur_path != baseline.old_path
            and any(tok in cur_path for tok in ("/thank", "/confirm", "/submitted", "/success"))
        )
        if new_receipts or path_confirmed:
            break
    if new_receipts or path_confirmed:
        return {"status": "submitted", "reason": "", "application_id": "", "url": job_url, "confirmation": body.strip()[:200]}
    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_after_submit", "application_id": "", "url": job_url}
    err_text = _visible_validation_text(page)
    if err_text and re.search(r"(required|invalid|please|must|enter|select|missing)", err_text, re.I):
        return {"status": "needs_review", "reason": f"form_validation_after_submit: {err_text[:80]}", "application_id": "", "url": job_url}
    return {"status": "needs_review", "reason": "submission_unverified", "application_id": "", "url": job_url}
