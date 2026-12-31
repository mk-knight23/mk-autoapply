"""Dice Remote Easy Apply Playwright driver."""

from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urlencode

from playwright.sync_api import Error as PlaywrightError, Page

from core.common.lifecycle import paused_before_submit
from core.common import evidence
from core.common.form_filler import fill_form_fields, is_visible_captcha
from core.common.lifecycle import capture_submission_baseline, verify_post_submit_outcome
from core.common.logger import get_logger
from core.platforms.ats.overflow import classify_ats, record_overflow_url

logger = get_logger(__name__)

_CONFIRM_RE = re.compile(
    r"(application submitted|you applied|your application has been submitted|application sent|thank you for applying)",
    re.I,
)


def extract_job_id_from_url(url: str) -> str | None:
    """Extract Dice UUID from a job-detail or job-applications URL."""
    m = re.search(r"/(?:job-detail|job-applications)/([0-9a-fA-F-]{8,64})", url or "")
    return m.group(1) if m else None


def build_search_url(
    keywords: str = "AI Engineer",
    remote_only: bool = True,
    easy_apply_only: bool = True,
    page_num: int = 1,
) -> str:
    """Build a canonical Dice job search URL."""
    params: dict[str, str | int] = {"q": keywords, "page": max(1, page_num)}
    if remote_only:
        params["filters.workplaceTypes"] = "Remote"
    if easy_apply_only:
        params["filters.easyApply"] = "true"
    return f"https://www.dice.com/jobs?{urlencode(params)}"


def is_blocked(page: Page) -> bool:
    """Return True if a visible bot/captcha gate blocks Dice."""
    return is_visible_captcha(page)


def is_logged_in(page: Page) -> bool:
    """Return True when Dice does not redirect to login."""
    if "/dashboard/login" in (page.url or "").lower():
        return False
    try:
        login_links = page.locator('a[href*="/dashboard/login"]:visible').count()
        profile_links = page.locator('a[href*="/dashboard/profile"], button[aria-label*="profile" i]').count()
        if profile_links > 0:
            return True
        if login_links > 0:
            return False
    except Exception:
        pass
    return "/dashboard/login" not in (page.url or "").lower()


def extract_job_cards(page: Page) -> list[dict[str, str]]:
    """Extract Dice job cards linking to /job-detail/<uuid>."""
    raw = page.evaluate(
        """() => {
            const seen = new Set();
            const items = [];
            const links = Array.from(document.querySelectorAll('a[href*="/job-detail/"]'));
            for (const a of links) {
                const href = (a.href || '').split('?')[0].trim();
                const title = (a.innerText || '').trim();
                if (!href || !title || seen.has(href)) continue;
                seen.add(href);
                const card = a.closest('[data-cy="card"], [role="listitem"], div') || a.parentElement;
                let company = '';
                if (card) {
                    const compEl = card.querySelector('a[href*="/company-profile/"], [data-cy*="company"]');
                    company = compEl ? (compEl.innerText || '').trim() : '';
                }
                items.push({title, company, url: href});
            }
            return items;
        }"""
    )
    out: list[dict[str, str]] = []
    for row in raw or []:
        url = str(row.get("url") or "").strip()
        jid = extract_job_id_from_url(url) or hashlib.sha1(url.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
        out.append(
            {
                "id": jid,
                "title": str(row.get("title") or "").strip(),
                "company": str(row.get("company") or "").strip(),
                "url": url,
            }
        )
    return out


def apply_to_job(
    page: Page,
    job: dict[str, Any],
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    ats_queue: str = "queue/ats_overflow.jsonl",
) -> dict[str, Any]:
    """Open a Dice job detail page, trigger Easy Apply wizard, fill steps, and optionally submit."""
    job_url = str(job.get("url") or "").strip()
    title = str(job.get("title") or "").strip()
    company = str(job.get("company") or "").strip()
    if not job_url:
        return {"status": "failed", "reason": "missing_job_url"}

    page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1500)

    if is_blocked(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}

    # Check if external ATS link exists on page
    try:
        ext_links = page.evaluate(
            """() => Array.from(document.querySelectorAll('a[href]')).map(a => a.href || '')"""
        )
        for href in ext_links or []:
            ats_kind = classify_ats(href)
            if ats_kind in {"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters"}:
                record_overflow_url("dice", title, company, href, queue_path=ats_queue)
                return {"status": "skipped", "reason": f"offsite_{ats_kind}_captured", "url": href}
    except Exception:
        pass

    apply_btn = page.locator(
        'apply-button-wc, a:has-text("Apply Now"), button:has-text("Apply Now"), button:has-text("Easy Apply")'
    ).first
    if not apply_btn.count() or not apply_btn.is_visible():
        return {"status": "skipped", "reason": "no_apply_button", "url": job_url}

    ctx = page.context
    pages_before = list(ctx.pages)
    apply_btn.click()
    page.wait_for_timeout(1800)

    _new_pages = [p for p in ctx.pages if p not in pages_before]
    if _new_pages:
        new_tab = _new_pages[-1]
        try:
            new_tab.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        new_url = new_tab.url or ""
        try:
            from core.common.tab_registration import adopt_page, release_driver_page, tab_id_for_page

            adopt_page(new_tab, kind="popup", platform="dice", parent_tab_id=tab_id_for_page(page))
            release_driver_page(new_tab, final_state="COMPLETED", reason="dice_popup_captured")
        except Exception:
            pass
        try:
            new_tab.close()
        except Exception:
            pass
        ats_kind = classify_ats(new_url)
        if ats_kind in {"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters"}:
            record_overflow_url("dice", title, company, new_url, queue_path=ats_queue)
            return {"status": "skipped", "reason": f"offsite_{ats_kind}_captured", "url": new_url}
        return {"status": "skipped", "reason": "external_redirect", "url": new_url}

    cur_url = page.url or ""
    if "/dashboard/login" in cur_url.lower():
        return {"status": "blocked", "reason": "needs_login", "url": cur_url}

    if is_blocked(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": cur_url}

    ats_kind = classify_ats(cur_url)
    if ats_kind in {"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters"}:
        record_overflow_url("dice", title, company, cur_url, queue_path=ats_queue)
        return {"status": "skipped", "reason": f"offsite_{ats_kind}_captured", "url": cur_url}

    total_filled = 0
    for _ in range(8):
        if is_blocked(page):
            return {"status": "blocked", "reason": "captcha_challenge", "url": page.url}

        ok, step_filled, skip_reason = fill_form_fields(
            page,
            page,
            answer_bank,
            profile,
            answers_path=answers_path,
            job_title=title,
            company=company,
            require_all_required=False,
        )
        total_filled += step_filled
        if not ok:
            return {"status": "skipped", "reason": skip_reason or "form_incomplete", "url": page.url}

        submit_btn = page.locator('button:has-text("Submit"), button[type="submit"]:has-text("Apply")').first
        if submit_btn.count() and submit_btn.is_visible():
            if not send:
                return {"status": "dry_run", "reason": "send_disabled", "url": page.url, "filled": total_filled}
            baseline = capture_submission_baseline(page, page, confirm_re=_CONFIRM_RE)
            if not baseline.baseline_available:
                return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": page.url, "filled": total_filled}
            try:
                if paused_before_submit(page):
                    return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
                submit_btn.click()
            except PlaywrightError as exc:
                logger.warning("Dice submit click outcome unknown (%s)", type(exc).__name__)
                return {"status": "submission_unknown", "reason": "dice_no_confirmation", "url": page.url, "filled": total_filled}
            status, reason = verify_post_submit_outcome(
                page,
                page,
                baseline,
                platform="dice",
                confirm_re=_CONFIRM_RE,
                poll_attempts=3,
                poll_interval_ms=800,
            )
            if status == "submitted":
                evidence.save_submission_evidence(page, page.url, "dice", "dice_submitted")
            return {"status": status, "reason": reason, "url": page.url, "filled": total_filled}

        next_btn = page.locator('button:has-text("Next"), button:has-text("Continue"), button:has-text("Review")').first
        if next_btn.count() and next_btn.is_visible():
            next_btn.click()
            page.wait_for_timeout(1200)
            continue
        break

    return {"status": "skipped", "reason": "wizard_incomplete", "url": page.url, "filled": total_filled}
