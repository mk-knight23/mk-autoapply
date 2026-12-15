"""Greenhouse ATS form driver (supports React job-boards, classic boards, and ?gh_jid embeds)."""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import FrameLocator, Page

from core.common.browser import goto_with_retry
from core.common.form_filler import dismiss_cookie_banner, fill_form_fields, find_visible_submit_button, is_visible_captcha, safe_fill_text
from core.common.resumes import select_resume_for_job

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|application has been received|your application was submitted|thanks for applying|we have received your application)",
    re.I,
)
_GH_SUBMIT_SELECTORS = (
    "#submit_app",
    'button[type="submit"]:has-text("Submit application")',
    'button[type="submit"]:has-text("Submit Application")',
    'input[type="submit"]',
    'button[type="submit"]',
)


def _resolve_greenhouse_root(page: Page) -> Page | FrameLocator:
    """Return the Greenhouse iframe FrameLocator when embedded cleanly, otherwise the main Page."""
    try:
        if page.locator('#first_name, #submit_app, button[type="submit"]:has-text("Submit application")').count() > 0:
            return page
        iframe = page.locator('#grnhse_iframe, iframe[src*="greenhouse.io/embed"]').first
        if iframe.count() > 0:
            return page.frame_locator('#grnhse_iframe, iframe[src*="greenhouse.io/embed"]').first
    except Exception:
        pass
    return page


def _wait_for_form_ready(root: Page | FrameLocator, page: Page, timeout_s: float = 12.0) -> bool:
    """Poll until the Greenhouse form controls exist inside `root` (embedded iframes render late).

    The old flow checked a selector on the outer page, got a hit on the iframe element
    itself, and filled nothing when the iframe document had not finished rendering —
    producing "First Name*" validation errors on custom careers sites.
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if (
                root.locator('#first_name, input[name="first_name"], input[type="file"]').count() > 0
                or root.locator('input[role="combobox"]').count() > 0
            ):
                return True
        except Exception:
            pass
        try:
            page.wait_for_timeout(400)
        except Exception:
            time.sleep(0.4)
    return False


_EMPTY_REQUIRED_JS = """() => {
  const vis = (el) => !!(el && el.getClientRects().length > 0);
  const labelFor = (el) => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${el.id}"]`); if (l) t = l.innerText || ''; }
    if (!t) {
      const ids = el.getAttribute('aria-labelledby') || '';
      t = ids.split(/\\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim();
    }
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) {
      const c = el.closest('.select__container, .select, [class*="fieldEntry"], .application-question, .field');
      const l = c ? c.querySelector('label, legend') : null;
      if (l) t = l.innerText || '';
    }
    return t.replace(/\\s+/g, ' ').trim();
  };
  const els = document.querySelectorAll(
    'input[aria-required="true"], input[required], textarea[aria-required="true"], textarea[required], select[aria-required="true"], select[required]'
  );
  for (const el of els) {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'file' || type === 'hidden' || type === 'checkbox' || type === 'radio') continue;
    if (!vis(el)) continue;
    let empty = false;
    if ((el.getAttribute('role') || '') === 'combobox') {
      if ((el.id || '').includes('iti-')) continue;
      const ctl = el.closest('.select__control');
      const chosen = ctl ? ctl.querySelector('.select__single-value, .select__multi-value__label') : null;
      empty = !(chosen && chosen.innerText.trim()) && !(el.value || '').trim();
    } else if (el.tagName === 'SELECT') {
      empty = !el.value;
    } else {
      empty = !(el.value || '').trim();
    }
    if (empty) return labelFor(el) || el.id || el.name || el.tagName;
  }
  return '';
}"""


def _first_empty_required(root: Page | FrameLocator) -> str:
    """Return the label of the first visible, required, still-empty control, or ''."""
    try:
        return str(root.locator("body").first.evaluate(_EMPTY_REQUIRED_JS) or "").strip()
    except Exception:
        return ""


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
    """Open a Greenhouse job URL, fill the application form, and optionally submit."""
    goto_with_retry(page, job_url)
    try:
        page.wait_for_selector('#submit_app, button[type="submit"]:has-text("Submit application"), #grnhse_iframe, #first_name', timeout=5000)
    except Exception:
        pass
    page.wait_for_timeout(800)

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}

    apply_trigger = page.locator('#apply_button, a[href="#app"], button:has-text("Apply for this job"), button:has-text("Apply")').first
    if find_visible_submit_button(page, _GH_SUBMIT_SELECTORS) is None and apply_trigger.count() and apply_trigger.is_visible():
        try:
            apply_trigger.click()
            page.wait_for_timeout(1200)
        except Exception:
            pass

    root = _resolve_greenhouse_root(page)
    _wait_for_form_ready(root, page)

    title = job_title
    if not title:
        try:
            h1 = root.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except Exception:
            pass

    # Fill classic Greenhouse IDs if present on classic boards
    classic_pairs = [
        ("#first_name", str(profile.get("firstName") or "")),
        ("#last_name", str(profile.get("lastName") or "")),
        ("#email", str(profile.get("email") or "")),
        ("#phone", str(profile.get("phone") or "")),
    ]
    for selector, value in classic_pairs:
        if not value:
            continue
        loc = root.locator(selector).first
        try:
            if loc.count() and loc.is_visible():
                cur = (loc.input_value() or "").strip()
                if cur.lower() != value.strip().lower():
                    safe_fill_text(loc, value, page)
        except Exception:
            pass

    resume_path = select_resume_for_job(title, profile)
    file_input = root.locator('input[type="file"]').first
    if resume_path and Path(resume_path).exists() and file_input.count():
        try:
            file_input.set_input_files(str(Path(resume_path).resolve()))
            page.wait_for_timeout(500)
        except Exception:
            pass

    ok, filled, skip_reason = fill_form_fields(
        root,
        page,
        answer_bank,
        profile,
        answers_path=answers_path,
        job_title=title,
        company=company,
        require_all_required=False,
    )
    if not ok:
        return {"status": "skipped", "reason": skip_reason or "form_incomplete", "url": job_url, "filled": filled}

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url, "filled": filled}

    empty_required = _first_empty_required(root)
    if empty_required:
        # A required control is still blank (e.g. "Country of Residence" whose picker
        # only offers US/Canada). Submitting would only produce a server-side
        # validation error, so skip cleanly and name the exact blocker.
        return {"status": "skipped", "reason": f"required_field_empty: {empty_required}"[:200], "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(root, _GH_SUBMIT_SELECTORS)
    if submit_btn is None:
        return {"status": "skipped", "reason": "no_submit_button", "url": job_url, "filled": filled}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "url": job_url, "filled": filled}

    dismiss_cookie_banner(page)
    submit_btn.click()
    body_text = ""
    for _ in range(4):
        page.wait_for_timeout(1000)
        if is_visible_captcha(page):
            return {"status": "blocked", "reason": "captcha_after_submit", "url": job_url, "filled": filled}
        try:
            body_text = root.locator("body").inner_text()[:2500]
        except Exception:
            try:
                body_text = page.locator("body").inner_text()[:2500]
            except Exception:
                body_text = ""
        if "confirmation" in page.url.lower() or _CONFIRM_RE.search(body_text):
            return {"status": "submitted", "reason": "greenhouse_submitted", "url": job_url, "filled": filled}
        if "verification code" in body_text.lower() or "security code" in body_text.lower():
            return {"status": "skipped", "reason": "greenhouse_email_verification_required", "url": job_url, "filled": filled}

    err_text = ""
    try:
        err_el = root.locator('[role="alert"]:visible, [class*="error" i]:visible').first
        if err_el.count():
            err_text = (err_el.inner_text() or "").strip().splitlines()[0][:80]
    except Exception:
        pass
    reason = f"greenhouse_validation: {err_text}" if err_text else "greenhouse_no_confirmation"
    return {"status": "failed", "reason": reason, "url": job_url, "filled": filled}
