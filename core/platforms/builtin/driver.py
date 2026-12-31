"""BuiltIn Remote AI Playwright search & ATS overflow capture driver."""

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


def extract_job_id_from_url(url: str) -> str | None:
    """Extract numeric or slug ID from a BuiltIn job URL."""
    m = re.search(r"/job/[^/]+/([0-9]+)|/job/([A-Za-z0-9_-]+)$", url or "")
    if m:
        return m.group(1) or m.group(2)
    return hashlib.sha1((url or "").encode("utf-8"), usedforsecurity=False).hexdigest()[:16] if url else None


def build_search_url(keywords: str = "AI Engineer", remote_only: bool = True, page_num: int = 1) -> str:
    """Build a BuiltIn job search URL."""
    params: dict[str, str | int] = {"search": keywords}
    if page_num > 1:
        params["page"] = page_num
    base = "https://builtin.com/jobs/remote" if remote_only else "https://builtin.com/jobs"
    return f"{base}?{urlencode(params)}"


def is_blocked(page: Page) -> bool:
    """Return True if a visible anti-bot challenge is active."""
    return is_visible_captcha(page)


def is_logged_in(page: Page) -> bool:
    """Return True when BuiltIn session appears authenticated."""
    if "/auth/login" in (page.url or "").lower():
        return False
    try:
        if page.locator('a[href*="/auth/login"]:visible, a:has-text("LOG IN TO APPLY"):visible').count() > 0:
            return False
    except Exception:
        pass
    return True


def extract_job_cards(page: Page) -> list[dict[str, str]]:
    """Extract BuiltIn job cards linking to /job/... pages."""
    raw = page.evaluate(
        """() => {
            const seen = new Set();
            const items = [];
            for (const a of document.querySelectorAll('a[href*="/job/"]')) {
                const href = (a.href || '').split('?')[0].trim();
                const title = (a.innerText || '').trim();
                if (!href || !title || title.length < 3 || seen.has(href)) continue;
                seen.add(href);
                const card = a.closest('[data-id="job-card"], article, div') || a.parentElement;
                let company = '';
                if (card) {
                    const comp = card.querySelector('a[href*="/company/"], [data-id="company-title"]');
                    company = comp ? (comp.innerText || '').trim() : '';
                }
                items.push({title, company, url: href});
            }
            return items;
        }"""
    )
    out: list[dict[str, str]] = []
    for row in raw or []:
        url = str(row.get("url") or "").strip()
        out.append(
            {
                "id": extract_job_id_from_url(url) or hashlib.sha1(url.encode("utf-8"), usedforsecurity=False).hexdigest()[:16],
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
    """Open a BuiltIn listing, capture supported external ATS destinations, or submit onsite form if logged in."""
    job_url = str(job.get("url") or "").strip()
    title = str(job.get("title") or "").strip()
    company = str(job.get("company") or "").strip()
    if not job_url:
        return {"status": "failed", "reason": "missing_job_url"}

    page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1500)

    if is_blocked(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}

    # Direct ATS links exposed on BuiltIn detail pages don't even need BuiltIn auth
    try:
        hrefs = page.evaluate("""() => Array.from(document.querySelectorAll('a[href]')).map(a => a.href || '')""")
        for href in hrefs or []:
            ats_kind = classify_ats(href)
            if ats_kind in {"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters"}:
                record_overflow_url("builtin", title, company, href, queue_path=ats_queue)
                return {"status": "skipped", "reason": f"offsite_{ats_kind}_captured", "url": href}
    except Exception:
        pass

    login_cta = page.locator('a[href*="/auth/login"]:has-text("APPLY"), a:has-text("LOG IN TO APPLY")').first
    if login_cta.count() and login_cta.is_visible():
        return {"status": "blocked", "reason": "needs_login", "url": job_url}

    apply_btn = page.locator('button:has-text("Apply"), a[data-id="apply-button"], a:has-text("Apply Now")').first
    if not apply_btn.count() or not apply_btn.is_visible():
        return {"status": "skipped", "reason": "no_apply_button", "url": job_url}

    ctx = page.context
    pages_before = list(ctx.pages)
    apply_btn.click()
    page.wait_for_timeout(1800)

    if "/auth/login" in (page.url or "").lower():
        return {"status": "blocked", "reason": "needs_login", "url": page.url}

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

            adopt_page(new_tab, kind="popup", platform="builtin", parent_tab_id=tab_id_for_page(page))
        except Exception:
            pass
        try:
            release_driver_page(new_tab, final_state="COMPLETED", reason="builtin_popup_captured")
        except Exception:
            pass
        try:
            new_tab.close()
        except Exception:
            pass
        ats_kind = classify_ats(new_url)
        if ats_kind in {"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters"}:
            record_overflow_url("builtin", title, company, new_url, queue_path=ats_queue)
            return {"status": "skipped", "reason": f"offsite_{ats_kind}_captured", "url": new_url}
        return {"status": "skipped", "reason": "external_redirect", "url": new_url}

    same_url = page.url or ""
    same_ats = classify_ats(same_url)
    if same_ats in {"greenhouse", "lever", "ashby", "workable", "recruitee", "teamtailor", "smartrecruiters"}:
        record_overflow_url("builtin", title, company, same_url, queue_path=ats_queue)
        return {"status": "skipped", "reason": f"offsite_{same_ats}_captured", "url": same_url}

    ok, filled, skip_reason = fill_form_fields(
        page,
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

    submit_btn = page.locator('button[type="submit"]:has-text("Submit"), button[type="submit"]:has-text("Apply")').first
    if not submit_btn.count() or not submit_btn.is_visible():
        return {"status": "skipped", "reason": "no_submit_button", "url": job_url, "filled": filled}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "url": job_url, "filled": filled}

    baseline = capture_submission_baseline(page, page)
    if not baseline.baseline_available:
        return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": job_url, "filled": filled}
    try:
        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
        submit_btn.click()
    except PlaywrightError as exc:
        logger.warning("BuiltIn submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "builtin_no_confirmation", "url": job_url, "filled": filled}

    status, reason = verify_post_submit_outcome(
        page,
        page,
        baseline,
        platform="builtin",
        poll_attempts=3,
        poll_interval_ms=800,
    )
    if status == "submitted":
        evidence.save_submission_evidence(page, job_url, "builtin", "builtin_submitted")
    return {"status": status, "reason": reason, "url": job_url, "filled": filled}
