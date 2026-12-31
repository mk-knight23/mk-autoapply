"""Ashby ATS form driver."""

from __future__ import annotations

import logging
import re
from collections import Counter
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
from core.common.lifecycle import capture_submission_baseline, extract_visible_validation_error, receipt_blocker

logger = logging.getLogger(__name__)

_CONFIRM_RE = re.compile(
    r"("
    r"application submitted"
    r"|application was submitted"
    r"|application has been submitted"
    r"|application is submitted"
    r"|application successfully submitted"
    r"|application has been received"
    r"|application was received"
    r"|application received"
    r"|your application has been submitted"
    r"|your application was submitted"
    r"|your application has been received"
    r"|your application was received"
    r"|successfully submitted"
    r"|submitted successfully"
    r"|thank you for applying"
    r"|thank you for your application"
    r"|thanks for applying"
    r"|thanks for your application"
    r"|we have received your application"
    r"|we received your application"
    r"|we've received your application"
    r"|we have got your application"
    r"|we've got your application"
    r")",
    re.I,
)
_ASHBY_SUBMIT_SELECTORS = (
    'button[type="submit"]:has-text("Submit Application")',
    'button:has-text("Submit Application")',
    'button[type="submit"]:has-text("Submit application")',
    'button[type="submit"]:has-text("Submit")',
)
# Bounded post-submit polling: never loop unbounded, early-exit on any clear signal.
_CONFIRM_POLL_ATTEMPTS = 14
_CONFIRM_POLL_INTERVAL_MS = 1000
# Read the whole body: a long job description can push the success view past any
# small head window, which silently hid valid confirmations before.
_BODY_TEXT_LIMIT = 20000
# Final URL path segments Ashby boards redirect to after a successful submit.
_CONFIRM_PATH_SEGMENTS = frozenset({
    "submitted",
    "confirmation",
    "confirm",
    "thank-you",
    "thankyou",
    "thanks",
    "success",
    "application-submitted",
    "post-apply",
    "applied",
})
# Route suffixes ("/application/thank-you-confirmation", "...-submitted") used by
# older Ashby boards; matched only within the last two path segments.
_CONFIRM_PATH_SUFFIXES = ("-submitted", "-confirmation", "-thanks", "-thank-you", "-success")

# Common country label variants used by Ashby location options ("USA" vs "United States").
_COUNTRY_ALIASES = {
    "united states": ("united states", "united states of america", "usa", "us"),
    "usa": ("united states", "united states of america", "usa", "us"),
    "us": ("united states", "united states of america", "usa", "us"),
    "united kingdom": ("united kingdom", "uk", "great britain"),
    "uk": ("united kingdom", "uk", "great britain"),
    "united arab emirates": ("united arab emirates", "uae"),
    "uae": ("united arab emirates", "uae"),
}


def _country_filter(country: str) -> re.Pattern[str]:
    """Match a dropdown option ending in the country label or a known alias."""
    key = country.strip().casefold()
    aliases = _COUNTRY_ALIASES.get(key, (country.strip(),))
    body = "|".join(re.escape(a) for a in aliases)
    return re.compile(r"(?:^|,\s*)(?:" + body + r")$", re.I)



def _read_body_text(page: Any) -> str:
    """Best-effort visible body text; empty string when the page cannot be read."""
    try:
        text = page.locator("body").inner_text(timeout=2500)
    except (PlaywrightError, AttributeError, TypeError):
        try:
            text = page.inner_text("body", timeout=2500)
        except (PlaywrightError, AttributeError, TypeError):
            return ""
    try:
        return str(text or "")[:_BODY_TEXT_LIMIT]
    except Exception:  # noqa: BLE001 - unreadable page must not break polling
        return ""


def _confirm_phrase_counts(text: str) -> Counter[str]:
    try:
        return Counter(m.casefold() for m in _CONFIRM_RE.findall(text or ""))
    except Exception:  # noqa: BLE001
        return Counter()


def _new_confirmation_phrases(body_text: str, pre_submit_text: str, baseline: Any) -> set[str]:
    """Confirmation phrases that appear more often after submit than before it.

    Differential by design: wording already on the page pre-submit (job description,
    FAQ) never counts as a confirmation, and if the pre-submit body was unreadable
    the baseline's matched phrases are still excluded.
    """
    current = _confirm_phrase_counts(body_text)
    if not current:
        return set()
    previous_matches = set(getattr(baseline, "previous_matches", set()) or set())
    if pre_submit_text:
        before = _confirm_phrase_counts(pre_submit_text)
    else:
        before = Counter({phrase: 1 for phrase in previous_matches})
    fresh = {phrase for phrase, count in current.items() if count > before.get(phrase, 0)}
    return fresh - previous_matches


def _path_confirms_submission(current_url: str, old_path: str) -> bool:
    """True only when the post-submit path changed to a known confirmation route."""
    try:
        cur_path = urlparse(current_url or "").path.rstrip("/").lower()
    except Exception:  # noqa: BLE001
        return False
    old_norm = (old_path or "").rstrip("/").lower()
    if not cur_path or cur_path == old_norm:
        return False
    segments = [seg for seg in cur_path.split("/") if seg]
    if not segments:
        return False
    # The path must have changed (checked above); accept the last two segments so
    # "/application/thank-you" and "...-submitted" still confirm.
    return any(seg in _CONFIRM_PATH_SEGMENTS or seg.endswith(_CONFIRM_PATH_SUFFIXES)
               for seg in segments[-2:])


def _visible_confirmation_heading(page: Any) -> str:
    """Confirmation wording from visible headings (fallback when body text is unreadable)."""
    try:
        heads = page.locator("h1, h2, h3")
        count = min(int(heads.count() or 0), 12)
    except Exception:  # noqa: BLE001
        return ""
    for idx in range(count):
        try:
            el = heads.nth(idx)
            try:
                if not el.is_visible():
                    continue
            except Exception:  # noqa: BLE001
                pass
            text = str(el.inner_text() or "").strip()
        except Exception:  # noqa: BLE001
            continue
        if text and _CONFIRM_RE.search(text):
            return text[:200]
    return ""


def _extract_company_from_url(job_url: str) -> str:
    parts = [p for p in urlparse(job_url).path.split("/") if p]
    return parts[0].replace("-", " ").title() if parts else ""


def _select_known_city(page: Page, answers: dict[str, str], profile: dict[str, Any]) -> bool:
    """Select a city/country match in Ashby's location combobox (resilient to city naming)."""
    field = page.locator('[data-field-path="_systemfield_location"] input[role=combobox]:visible')
    if not field.count():
        return True
    try:
        if field.count() == 1 and (field.input_value() or "").strip():
            return True
    except PlaywrightError:
        pass
    city = str(answers.get("City") or answers.get("City*") or answers.get("Current location")
               or profile.get("city") or "").split(",")[0].strip()
    country = str(profile.get("country") or answers.get("Country") or "").strip()
    if not city or city.casefold() in {"remote", "anywhere", country.casefold()} or field.count() != 1:
        return False
    try:
        field.fill(city)
        city_pattern = re.compile(r"^" + re.escape(city) + r"(?:,|$)", re.I)
        options = page.get_by_role("option", name=city_pattern)
        options.first.wait_for(state="visible", timeout=3500)
        if country:
            filtered = options.filter(has_text=_country_filter(country))
            if filtered.count() >= 1:
                options = filtered
            elif options.count() == 1:
                # Country labels rarely match textually ("United States" vs
                # "Portland, Oregon, USA"). A single unambiguous city match wins;
                # never substitute a country for a city or guess between options.
                logger.info("ashby: country label mismatch for %r; using unique city match", country)
            else:
                return False
        if options.count() < 1:
            return False
        options.first.click(timeout=2500)
        page.wait_for_timeout(550)
        return bool(city_pattern.match((field.input_value() or "").strip()))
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


_ASHBY_GENERIC_BANNER = "your form needs corrections"
_ASHBY_INVALID_FIELD_SELECTORS = (
    'input[aria-invalid="true"]:visible',
    'textarea[aria-invalid="true"]:visible',
    'select[aria-invalid="true"]:visible',
    '[aria-invalid="true"]:visible',
)
_ASHBY_INLINE_ERROR_SELECTORS = (
    '[role="alert"]:visible',
    '[class*="error" i]:visible',
    '[data-testid*="error" i]:visible',
)


def _element_label(el: Any) -> str:
    """Best-effort human label for a form control (aria-label, <label>, placeholder, text, name)."""
    for attr in ("aria-label", "placeholder"):
        try:
            raw = (el.get_attribute(attr) or "").strip()
        except Exception:
            raw = ""
        if raw:
            return raw.splitlines()[0][:100]
    try:
        raw = (el.evaluate(
            "el => {"
            " const labels = el.labels || [];"
            " if (labels.length && labels[0]) return (labels[0].innerText || labels[0].textContent || '').trim();"
            " const id = el.id || '';"
            " if (id) { const ref = document.querySelector('label[for=\"' + id + '\"]');"
            "  if (ref) return (ref.innerText || ref.textContent || '').trim(); }"
            " const by = el.getAttribute('aria-labelledby') || '';"
            " if (by) { const n = document.getElementById(by);"
            "  if (n) return (n.innerText || n.textContent || '').trim(); }"
            " return '';"
            "}"
        ) or "").strip()
    except Exception:
        raw = ""
    if raw:
        return raw.splitlines()[0][:100]
    try:
        raw = (el.inner_text() or "").strip()
    except Exception:
        raw = ""
    if raw:
        return raw.splitlines()[0][:100]
    try:
        name = (el.get_attribute("name") or "").strip()
    except Exception:
        name = ""
    if name:
        return name.replace("_", " ").replace("-", " ").strip()[:100]
    return ""


def _first_ashby_field_error(target: Any) -> str:
    """Name the first visible invalid field (aria-invalid) or inline error text near inputs."""
    for sel in _ASHBY_INVALID_FIELD_SELECTORS:
        try:
            loc = target.locator(sel)
            count = loc.count()
        except Exception:
            continue
        for idx in range(min(count, 5)):
            try:
                el = loc.nth(idx)
                try:
                    if not el.is_visible():
                        continue
                except Exception:
                    pass
                label = _element_label(el)
            except Exception:
                continue
            if label:
                return label
    for sel in _ASHBY_INLINE_ERROR_SELECTORS:
        try:
            loc = target.locator(sel)
            count = loc.count()
        except Exception:
            continue
        for idx in range(min(count, 4)):
            try:
                el = loc.nth(idx)
                try:
                    if not el.is_visible():
                        continue
                except Exception:
                    pass
                raw = (el.inner_text() or "").strip()
            except Exception:
                continue
            if not raw:
                continue
            line = raw.splitlines()[0].strip()[:100]
            if line and _ASHBY_GENERIC_BANNER not in line.lower():
                return line
    return ""


def _ashby_validation_reason(err_text: str, root: Any, page: Any | None = None) -> str:
    """Build `ashby_validation: ...`; for the generic banner, name the first offending field."""
    text = (err_text or "").strip()
    if _ASHBY_GENERIC_BANNER in text.lower():
        field = ""
        for target in (root, page):
            if target is None:
                continue
            field = _first_ashby_field_error(target)
            if field:
                break
        if field:
            return f"ashby_validation: {field} — {text}"[:200]
    return f"ashby_validation: {text}"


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
        _st = str((result or {}).get("status") or "")
        if _st in ("submitted", "dry_run"):
            from core.common.lifecycle import resolve_submission_tab

            resolve_submission_tab(page, status=_st,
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
    from urllib.parse import urlsplit, urlunsplit

    target_url = job_url.strip()
    parts = urlsplit(target_url)
    path = parts.path or ""
    if "/application" not in path and not path.endswith("/"):
        target_url = urlunsplit((parts.scheme, parts.netloc, f"{path.rstrip('/')}/application", parts.query, parts.fragment))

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
    # Snapshot the pre-submit body so only NEW confirmation wording can count later.
    pre_submit_text = _read_body_text(page)
    try:
        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
        try:
            submit_btn.scroll_into_view_if_needed()
        except Exception:
            pass
        submit_btn.click()
    except PlaywrightError as exc:
        logger.warning("Ashby submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "ashby_unknown_result_after_submit", "url": job_url, "filled": filled}

    for _ in range(max(1, _CONFIRM_POLL_ATTEMPTS)):
        try:
            page.wait_for_timeout(_CONFIRM_POLL_INTERVAL_MS)
        except PlaywrightError:
            break
        if is_visible_captcha(page):
            return {"status": "blocked", "reason": "captcha_after_submit", "url": job_url, "filled": filled}

        body_text = _read_body_text(page)
        origin = getattr(baseline, "origin", "")
        current = urlparse(getattr(page, "url", "") or "")
        if origin and origin != f"{current.scheme}://{current.netloc}".lower():
            return {"status": "submission_unknown", "reason": "ashby_redirect_requires_review", "url": job_url, "filled": filled}
        blocker = receipt_blocker(body_text)
        if blocker:
            return {"status": "submission_unknown", "reason": f"ashby_{blocker}", "url": job_url, "filled": filled}
        inline_err = extract_visible_validation_error(page)
        if inline_err and not _CONFIRM_RE.search(inline_err):
            if (_path_confirms_submission(getattr(page, "url", "") or "", baseline.old_path)
                    or _new_confirmation_phrases(body_text, pre_submit_text, baseline)):
                return {"status": "submission_unknown", "reason": "ashby_conflicting_validation", "url": job_url, "filled": filled}
            field = _first_ashby_field_error(page)
            return {"status": "failed", "reason": _ashby_validation_reason(inline_err, page),
                    "validation": {"field": field, "stage": "post_submit"}, "url": job_url, "filled": filled}
        # 1) URL moved to a known confirmation route (query params/unchanged path never count).
        if _path_confirms_submission(getattr(page, "url", "") or "", baseline.old_path):
            evidence.save_submission_evidence(page, job_url, "ashby", "ashby_submitted")
            return {"status": "submitted", "reason": "ashby_submitted", "url": job_url, "filled": filled}

        # 2) New confirmation wording in the full visible body (not a short head slice).
        if _new_confirmation_phrases(body_text, pre_submit_text, baseline):
            evidence.save_submission_evidence(page, job_url, "ashby", "ashby_submitted")
            return {"status": "submitted", "reason": "ashby_submitted", "url": job_url, "filled": filled}
        # 2b) Heading fallback for when the body text is unreadable or clipped.
        heading = _visible_confirmation_heading(page)
        if heading and _new_confirmation_phrases(heading, pre_submit_text, baseline):
            evidence.save_submission_evidence(page, job_url, "ashby", "ashby_submitted")
            return {"status": "submitted", "reason": "ashby_submitted", "url": job_url, "filled": filled}

    # Submit was clicked but nothing confirmable appeared: record as submission_unknown
    # so the run-level guard excludes it from automatic retries until reconciled.
    return {
        "status": "submission_unknown",
        "reason": "ashby_unknown_result_after_submit",
        "url": job_url,
        "filled": filled,
    }
