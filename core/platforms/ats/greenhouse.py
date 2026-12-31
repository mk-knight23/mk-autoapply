"""Greenhouse ATS form driver (supports React job-boards, classic boards, and ?gh_jid embeds)."""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

from playwright.sync_api import Error as PlaywrightError, FrameLocator, Page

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
    safe_fill_text,
)
from core.common.lifecycle import capture_submission_baseline, verify_post_submit_outcome
from core.common.resumes import select_resume_for_job

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|thanks for submitting|application (?:has been |was |is )?(?:received|submitted|complete)|your application (?:was|has been) submitted|thanks for applying|we(?:'ve| have) received your application|successfully submitted|thanks for taking the time to apply|taking the time to apply to|application is on its way|your application (?:has|was) been received|we(?:'ll| will) be in touch)",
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


# Controls that prove a Greenhouse application form actually rendered. React job-boards
# name inputs `job_application[first_name]` and wrap the form in `form#application-form`;
# classic boards use `#first_name` / `input[name="first_name"]`.
_GREENHOUSE_READY_SELECTORS = (
    "#first_name",
    'input[name="first_name"]',
    'input[name="job_application[first_name]"]',
    "form#application-form input:visible",
    'input[type="file"]',
    'input[role="combobox"]',
)
# Employer-hosted forms (WordPress/CF7 "Easy apply" panels) use their own ids/classes
# (`#fullNameInput`, `select[name="country-name"]`, `input[type=submit][value="Apply now"]`)
# instead of Greenhouse's. Their panel is usually collapsed (display:none) until a toggler
# is clicked, and the CV file input stays hidden behind a checkbox, so neither the hidden
# panel nor the hidden file input may be treated as a ready form.
_APPLY_PANEL_SELECTORS = (
    ".apply-form-sm",
    "form.wpcf7-form",
    "form#application-form",
)
_APPLY_TRIGGER_SELECTORS = (
    ".form-toggler",
    'button:has-text("Easy Apply")',
    'button:has-text("Apply for this job")',
    "#apply_button",
    'a[href="#app"]',
)
_CF7_READY_SELECTORS = (
    'form.wpcf7-form input[type="text"]:visible',
    'form.wpcf7-form input[type="email"]:visible',
    'form.wpcf7-form input[type="tel"]:visible',
    'form.wpcf7-form textarea:visible',
    'form.wpcf7-form select:visible',
    'form.wpcf7-form button[type="submit"]:visible',
    'form.wpcf7-form input[type="submit"]:visible',
)
# reCAPTCHA v2 widgets (checkbox/anchor) are a hard blocker this driver cannot solve.
# Without this they fall through to form_not_ready and get retried forever.
_RECAPTCHA_V2_SELECTORS = (
    '.g-recaptcha:visible',
    'iframe[src*="recaptcha.com/recaptcha"]:visible',
    'iframe[src*="/recaptcha/api/anchor"]:visible',
    # Google's v2 checkbox renders `.../recaptcha/api2/anchor?...&size=normal`; only the
    # `size=normal` anchor is a challenge — the v3 badge uses the same path without it.
    'iframe[src*="recaptcha/api2/anchor"][src*="size=normal"]:visible',
    # Never match `iframe[title="reCAPTCHA"]:visible` alone: every Greenhouse page carries
    # the invisible v3/enterprise badge, which is an iframe titled "reCAPTCHA" and reports
    # as visible. Only a checkbox-sized widget (size=normal/large/compact) is a challenge.
    'iframe[title="reCAPTCHA"][src*="size=normal"]:visible',
    'iframe[title="reCAPTCHA"][src*="size=large"]:visible',
    'iframe[title="reCAPTCHA"][src*="size=compact"]:visible',
    'textarea[name="g-recaptcha-response"]:visible',
    '[data-sitekey][class*="g-recaptcha"]:visible',
)

# reCAPTCHA anchor sizes that render the interactive checkbox widget. `size=invisible`
# and the `/enterprise/anchor` badge are background v3 widgets, never a blocker.
_RECAPTCHA_V2_SIZES = ("size=normal", "size=large", "size=compact")


def _iframe_src_is_v2_challenge(src: str) -> bool:
    """True only when a reCAPTCHA iframe src is the interactive v2 checkbox widget."""
    low = (src or "").lower()
    if "recaptcha" not in low or "anchor" not in low:
        return False
    if "size=invisible" in low:
        return False
    return any(tok in low for tok in _RECAPTCHA_V2_SIZES)
# Slow React renders / embed iframes can appear after the first poll window; allow one
# extra bounded wait instead of failing with form_not_ready immediately.
_SECOND_WAIT_TIMEOUT_S = 18.0


def _visible_locator(root: Page | FrameLocator, selector: str) -> bool:
    """True when `selector` resolves to at least one visible element under `root`."""
    try:
        loc = root.locator(selector)
        if loc.count() <= 0:
            return False
        return bool(loc.first.is_visible())
    except Exception:
        return False


def _greenhouse_form_ready(root: Page | FrameLocator) -> bool:
    """Return True when `root` exposes a rendered application form control.

    Greenhouse controls first, then employer-hosted CF7 panels (`form.wpcf7-form`).
    Hidden legacy shells or a hidden CV file input do not count.
    """
    for sel in _GREENHOUSE_READY_SELECTORS:
        if _visible_locator(root, sel):
            return True
    for sel in _CF7_READY_SELECTORS:
        if _visible_locator(root, sel):
            return True
    return False


def _poll_for_form_ready(root: Page | FrameLocator, page: Page, timeout_s: float) -> bool:
    deadline = time.time() + max(0.0, float(timeout_s))
    while time.time() < deadline:
        if _greenhouse_form_ready(root):
            return True
        try:
            page.wait_for_timeout(400)
        except Exception:
            time.sleep(0.4)
    return _greenhouse_form_ready(root)


def _wait_for_form_ready(root: Page | FrameLocator, page: Page, timeout_s: float | None = None) -> bool:
    """Poll until a VISIBLE Greenhouse form field exists inside `root` (embedded iframes render late).

    Counting DOM nodes alone matched hidden legacy forms on custom careers pages (Dropbox), so we
    require a visible first-name/file/combobox control before filling. If the first window
    expires, one extra bounded wait (up to ~18s) covers slow React/iframe renders.

    With no explicit ``timeout_s`` the wait honours SLOW_PORTAL_TIMEOUT_SECONDS (default 120s)
    from the human-intervention config: a slow portal is waited for, never written off in 1-2s.
    """
    if timeout_s is None:
        try:
            from core.common.human_intervention import slow_portal_timeout_s

            timeout_s = slow_portal_timeout_s()
        except Exception:
            timeout_s = 12.0
    if _poll_for_form_ready(root, page, timeout_s):
        return True
    if timeout_s >= _SECOND_WAIT_TIMEOUT_S:
        return False
    return _poll_for_form_ready(root, page, _SECOND_WAIT_TIMEOUT_S)


def _apply_panel_visible(root: Page | FrameLocator) -> bool:
    """True when one of the collapsed employer apply panels is open now."""
    for panel_sel in _APPLY_PANEL_SELECTORS:
        try:
            panel = root.locator(panel_sel).first
            if panel.count() and panel.is_visible():
                return True
        except Exception:
            continue
    return False


def _reveal_apply_form(page: Page, root: Page | FrameLocator) -> bool:
    """Reveal a collapsed employer apply panel (e.g. N-iX's `.apply-form-sm` / `.form-toggler`).

    The panel starts as display:none and a toggler reveals it, so a readiness check alone
    would report form_not_ready on a perfectly valid form. Returns True only when the panel
    is actually visible afterwards.

    A cookie-consent backdrop or sticky header swallows the pointer event, so a plain click
    fails; on careers.n-ix.com a plain click can also land on a look-alike control that
    navigates to the job list. Each attempt is therefore verified: the click must open the
    panel and must not navigate away.
    """
    if _apply_panel_visible(root):
        return False
    for trigger_sel in _APPLY_TRIGGER_SELECTORS:
        try:
            trigger = root.locator(trigger_sel).first
            if not (trigger.count() and trigger.is_visible()):
                continue
        except Exception:
            continue
        start_url = ""
        try:
            start_url = page.url
        except Exception:
            pass
        for attempt in ("js", "force", "normal"):
            try:
                if attempt == "js":
                    trigger.evaluate("(el) => el.click()")
                elif attempt == "force":
                    trigger.click(timeout=2500, force=True)
                else:
                    trigger.click(timeout=2500)
            except Exception:
                continue
            try:
                page.wait_for_timeout(900)
                if start_url and page.url != start_url:
                    return False  # the click navigated away; the form is gone
            except Exception:
                pass
            if _apply_panel_visible(root):
                return True
        return False
    return False


def _recaptcha_v2_challenge(root: Page | FrameLocator, page: Page) -> bool:
    """True when a visible reCAPTCHA v2 widget blocks submission (v3/invisible ones are skipped)."""
    for scope in (root, page):
        for sel in _RECAPTCHA_V2_SELECTORS:
            if _visible_locator(scope, sel):
                return True
        try:
            frames = scope.locator('iframe[title="reCAPTCHA"]:visible')
            for i in range(frames.count()):
                src = frames.nth(i).get_attribute("src") or ""
                if _iframe_src_is_v2_challenge(src):
                    return True
        except Exception:
            pass
    return False


def _first_empty_required(root: Page | FrameLocator) -> str:
    return first_empty_required(root)



def _embedded_form_src(page: Page) -> str:
    try:
        srcs = page.locator("iframe").evaluate_all(
            "els => els.map(e => e.src || '').filter(s => s.indexOf('greenhouse') >= 0)"
        )
    except Exception:
        srcs = []
    for s in srcs or []:
        if s.startswith("http"):
            return s
    return ""


def _recover_embedded_form(page: Page, job_url: str):
    """Employer-hosted Greenhouse pages (Dropbox, Qualtrics, Stripe, Datadog) redirect to custom
    portals that hide the Greenhouse form. Try the canonical Greenhouse embed URL first, then an
    iframe src, then a visible Apply click."""
    jid = ""
    slug = ""
    try:
        u = urllib.parse.urlparse(job_url)
        q = urllib.parse.parse_qs(u.query)
        jid = (q.get("gh_jid") or [""])[0]
        if not jid:
            m = re.search(r"/jobs?/(\d+)", job_url)
            jid = m.group(1) if m else ""
        host = u.hostname or ""
        if "greenhouse.io" in host:
            parts = [p for p in u.path.split("/") if p]
            if parts and parts[0] not in ("embed", "job_app", "jobs"):
                slug = parts[0]
        else:
            labs = [p for p in host.split(".") if p not in ("www", "jobs", "job", "careers", "career", "com", "co", "io", "net", "org", "us", "en")]
            if labs:
                slug = labs[0]
    except Exception:
        pass
    if jid and slug:
        cands = [slug]
        if slug.endswith("hq") and len(slug) > 3:
            cands.append(slug[:-2])
        for sl in cands:
            try:
                goto_with_retry(page, f"https://boards.greenhouse.io/embed/job_app?for={sl}&token={jid}")
                page.wait_for_timeout(900)
                root = _resolve_greenhouse_root(page)
                if _wait_for_form_ready(root, page, timeout_s=8.0):
                    return root
            except Exception:
                continue
    src = _embedded_form_src(page)
    if src:
        try:
            goto_with_retry(page, src)
            page.wait_for_timeout(900)
            root = _resolve_greenhouse_root(page)
            if _wait_for_form_ready(root, page, timeout_s=8.0):
                return root
        except Exception:
            pass
    for sel in ('a:has-text("Apply for this job")', 'a:has-text("Apply now")', 'button:has-text("Apply now")',
                'a:has-text("Apply")', 'button:has-text("Apply")'):
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible():
                btn.click(timeout=2500)
                page.wait_for_timeout(1800)
                root = _resolve_greenhouse_root(page)
                if _wait_for_form_ready(root, page, timeout_s=6.0):
                    return root
                break
        except Exception:
            continue
    return _resolve_greenhouse_root(page)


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

    if is_expired_posting(page):
        return {"status": "skipped", "reason": "expired_posting", "url": job_url, "filled": 0}

    if is_visible_captcha(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}

    _elig = eligibility.scan_page(page, job_url=job_url, company=company or "", title=job_title or "")
    if eligibility.should_skip(_elig):
        return {"status": "skipped", "reason": f"ineligible_eligibility: {_elig.get('verdict')}", "url": job_url, "filled": 0}

    apply_trigger = page.locator('#apply_button, a[href="#app"], button:has-text("Apply for this job"), button:has-text("Apply")').first
    if find_visible_submit_button(page, _GH_SUBMIT_SELECTORS) is None and apply_trigger.count() and apply_trigger.is_visible():
        try:
            apply_trigger.click()
            page.wait_for_timeout(1200)
        except Exception:
            pass

    root = _resolve_greenhouse_root(page)
    # Employer panels are collapsed until their toggler is clicked; reveal first so the
    # readiness probe sees the real fields instead of a hidden shell.
    _reveal_apply_form(page, root)
    if _recaptcha_v2_challenge(root, page):
        # A visible v2 challenge cannot be solved by the driver: report it instead of
        # retrying the same form_not_ready failure every round.
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}
    if not _wait_for_form_ready(root, page):
        root = _recover_embedded_form(page, job_url)
        _reveal_apply_form(page, root)
        if not _wait_for_form_ready(root, page, timeout_s=6.0):
            if _recaptcha_v2_challenge(root, page):
                return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}
            return {"status": "failed", "reason": "form_not_ready", "url": job_url}

    title = job_title
    if not title:
        try:
            h1 = root.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except PlaywrightError:
            pass

    from core.common.form_filler import _clean_phone

    # Fill classic Greenhouse IDs if present on classic boards
    classic_pairs = [
        ("#first_name", str(profile.get("firstName") or "")),
        ("#last_name", str(profile.get("lastName") or "")),
        ("#email", str(profile.get("email") or "")),
        ("#phone", _clean_phone(str(profile.get("phone") or ""))),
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
        except PlaywrightError as exc:
            logger.debug("Classic Greenhouse field %s skipped: %s", selector, type(exc).__name__)

    resume_path = select_resume_for_job(title, profile)
    file_input = root.locator('input#resume, input[type="file"][name*="resume" i]').first
    if resume_path and Path(resume_path).exists() and file_input.count():
        try:
            if not file_input.evaluate("el => Boolean(el.files && el.files.length)"):
                file_input.set_input_files(str(Path(resume_path).resolve()))
                page.wait_for_timeout(500)
        except (PlaywrightError, OSError) as exc:
            logger.debug("Classic Greenhouse #resume upload skipped: %s", type(exc).__name__)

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

    if _recaptcha_v2_challenge(root, page):
        # The widget may render after the readiness probe; never submit with an unsolved challenge.
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url, "filled": filled}

    dismiss_cookie_banner(page)
    baseline = capture_submission_baseline(root, page, confirm_re=_CONFIRM_RE)
    if not baseline.baseline_available:
        return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": job_url, "filled": filled}
    try:
        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
        submit_btn.click()
    except PlaywrightError as exc:
        logger.warning("Greenhouse submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "greenhouse_no_confirmation", "url": job_url, "filled": filled}

    status, reason = verify_post_submit_outcome(
        root,
        page,
        baseline,
        platform="greenhouse",
        confirm_re=_CONFIRM_RE,
        confirm_path_suffixes=("/confirmation", "/thanks", "/submitted", "/application-submitted", "/post-apply"),
        poll_attempts=12,
        poll_interval_ms=1000,
    )
    if status == "submitted":
        evidence.save_submission_evidence(page, job_url, "greenhouse", "greenhouse_submitted")
    return {"status": status, "reason": reason, "url": job_url, "filled": filled}
