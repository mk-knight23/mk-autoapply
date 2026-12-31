"""Glassdoor and SimplyHired submission via the Indeed Apply engine.

Research (2026) is unambiguous: these are front doors, not independent application systems.

- Glassdoor Easy Apply requires a connected Indeed account and is the Indeed flow rendered
  in nested cross-origin frames or a new tab.
- SimplyHired's "One Touch Apply" routes through Indeed during the click; "Apply Now"
  listings leave for the employer's own site.

So there is exactly one submission engine to maintain. This module drives the portal page,
finds where the click actually lands, and hands the resulting Indeed Apply tab to the
Indeed driver rather than reimplementing the wizard.
"""

from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlsplit

from playwright.sync_api import Page

from core.common.logger import get_logger
from core.common.overlays import dismiss_cookie_consent
from core.platforms.indeed.driver import (
    _await_apply_tab,
    apply_to_job as indeed_apply,
)

logger = get_logger(__name__)


def _is_indeed_url(url: str) -> bool:
    """Return True only when url resolves to an official indeed.com HTTP/HTTPS host."""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        return parsed.scheme.lower() in {"http", "https"} and (host == "indeed.com" or host.endswith(".indeed.com"))
    except ValueError:
        return False


def _preserve_ambiguous_submit(result: dict[str, Any]) -> dict[str, Any]:
    """Never downgrade post-submit ambiguous failures to skipped/re-eligible."""
    if result.get("reason") in {"modal_incomplete_after_submit", "apply_tab_closed_after_submit"}:
        result["status"] = "submission_unknown"
    return result

PORTALS: dict[str, dict[str, Any]] = {
    "glassdoor": {
        "apply_selectors": (
            'button:has-text("Easy Apply")',
            'a:has-text("Easy Apply")',
            'button:has-text("Apply now")',
            'a:has-text("Apply now")',
            'button:has-text("Apply")',
            '[data-test="applyButton"]',
        ),
        "login_markers": ("sign in to apply", "sign in to continue", "create an account to apply"),
        "handoff_hosts": ("smartapply.indeed.com", "indeedapply", "indeed.com"),
    },
    "simplyhired": {
        "apply_selectors": (
            'button:has-text("One Touch Apply")',
            'a:has-text("One Touch Apply")',
            'button:has-text("Quick Apply")',
            'a:has-text("Quick Apply")',
            'button:has-text("Apply Now")',
            'a:has-text("Apply Now")',
            'button[data-testid*="apply" i]',
            'a[data-testid*="apply" i]',
            'button:has-text("Apply")',
            'a:has-text("Apply")',
        ),
        "login_markers": ("sign in to apply", "sign in to continue"),
        "handoff_hosts": ("smartapply.indeed.com", "indeedapply", "indeed.com"),
    },
}


def _is_challenge(page: Page, body: str) -> bool:
    """True when the portal is showing an anti-bot challenge instead of the listing.

    Measured on Glassdoor job pages: title 'Just a moment...' and body 'Humans only —
    Glassdoor has been built on the contributions of real employees…'. Search pages load
    fine while individual listings are challenged, so this must be checked per listing.
    """
    markers = (
        "just a moment", "humans only", "verify you are human", "additional verification",
        "unusual traffic", "checking your browser", "enable javascript and cookies",
    )
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    blob = f"{title} {body}"
    return any(m in blob for m in markers)


def _click_apply(page: Page, portal: str) -> tuple[bool, str]:
    cfg = PORTALS[portal]
    for sel in cfg["apply_selectors"]:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 6)):
                btn = loc.nth(i)
                if not btn.is_visible(timeout=700):
                    continue
                if btn.is_disabled():
                    continue
                label = (btn.inner_text(timeout=800) or "").strip()
                btn.click(timeout=4000)
                return True, label
        except Exception:
            continue
    return False, ""


def apply_via_portal(
    page: Page,
    url: str,
    portal: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    *,
    send: bool = False,
    assisted: bool = False,
    answers_path: str | None = "logs/unknown_questions.json",
    max_steps: int = 12,
    never_skip: bool = False,
    csv_path: str = "applications.csv",
    job_title: str = "",
    company: str = "",
    listing_url: str = "",
    pre_submit_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Open a portal listing, follow the apply click, and delegate to Indeed Apply."""
    if portal not in PORTALS:
        raise ValueError(f"unsupported portal {portal!r}")

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except Exception as exc:
        return {"status": "failed", "reason": f"portal_navigation_error: {str(exc)[:80]}", "url": url}

    page.wait_for_timeout(2500)
    dismiss_cookie_consent(page)

    # Already past the portal — the listing may redirect straight into Indeed Apply.
    if _is_indeed_url(page.url) and ("smartapply" in page.url.lower() or "indeedapply" in page.url.lower()):
        return _preserve_ambiguous_submit(
            indeed_apply(
                page,
                page.url,
                answer_bank,
                profile,
                send=send,
                assisted=assisted,
                answers_path=answers_path,
                max_steps=max_steps,
                never_skip=never_skip,
                csv_path=csv_path,
                job_title=job_title,
                company=company,
                listing_url=listing_url or url,
                pre_submit_check=pre_submit_check,
            )
        )

    body = ""
    try:
        body = (page.evaluate("() => document.body ? document.body.innerText : ''") or "").lower()
    except Exception:
        pass

    # Cloudflare's "Humans only" check sits on some Glassdoor listing pages. Detect it and
    # hand it back to the user: the engine never solves or bypasses a challenge, and driving
    # into one anyway just burns the listing and worsens the reputation score.
    if _is_challenge(page, body):
        return {"status": "blocked", "reason": "blocked_captcha", "url": url}

    if any(marker in body for marker in PORTALS[portal]["login_markers"]):
        return {"status": "skipped", "reason": "login_required", "url": url}

    preexisting_pages = set(page.context.pages)
    clicked, label = _click_apply(page, portal)
    if not clicked:
        # External employer destination or an unrendered control.
        return {"status": "skipped", "reason": "portal_no_apply_control", "url": url}

    page.wait_for_timeout(3500)

    # The handoff can be a new tab or an in-place navigation.
    target = _await_apply_tab(page, timeout_s=15, preexisting_pages=preexisting_pages)
    if target is page:
        for cand_p in reversed(list(page.context.pages)):
            if cand_p not in preexisting_pages:
                try:
                    if (cand_p.url or "").startswith("http"):
                        target = cand_p
                        break
                except Exception:
                    pass
    if target is not None and target is not page:
        try:
            from core.common.tab_registration import adopt_page, tab_id_for_page

            adopt_page(target, kind="popup", platform=portal, parent_tab_id=tab_id_for_page(page),
                       origin="portal_handoff_popup")
        except Exception:
            pass
    target_url = (target.url or "").lower()
    if not _is_indeed_url(target_url):
        # Still on the portal: the application continues on the employer's own site.
        offsite_url = ""
        try:
            cand = str(target.url or "").strip()
            cand_host = (urlsplit(cand).hostname or "").lower()
            if cand.startswith("http") and "simplyhired" not in cand_host and "glassdoor" not in cand_host:
                offsite_url = cand
        except Exception:
            offsite_url = ""
        if send and offsite_url:
            try:
                from core.direct.engine import apply_direct_job, load_direct_config

                dres = apply_direct_job(
                    page=target,
                    job={
                        "title": job_title,
                        "company": company,
                        "external_url": offsite_url,
                        "listing_url": url,
                        "source": portal,
                    },
                    answer_bank=answer_bank,
                    profile=profile,
                    send=True,
                    answers_path=answers_path or "logs/unknown_questions.json",
                    config=load_direct_config({}),
                )
                dstatus = str((dres or {}).get("status") or "")
                dreason = str((dres or {}).get("reason") or "")
                if dstatus in ("submitted", "submission_unknown", "blocked") or (
                    dstatus == "skipped" and not dreason.startswith("unsupported_ats_")
                ):
                    if dstatus not in ("submission_unknown", "blocked") and target is not None and target is not page:
                        try:
                            from core.common import human_intervention as _hi
                            from core.common.tab_registration import release_driver_page, tab_is_protected
                            if not _hi.page_is_protected(target) and not tab_is_protected(target):
                                release_driver_page(target, reason=dreason or dstatus)
                        except Exception:
                            pass
                    return {**dres, "offsite_url": offsite_url, "portal_click": label}
            except Exception:
                pass
        if target is not None and target is not page:
            try:
                from core.common import human_intervention as _hi
                from core.common.tab_registration import release_driver_page, tab_is_protected
                if not _hi.page_is_protected(target) and not tab_is_protected(target):
                    release_driver_page(target, reason="unavailable_offsite_ats")
            except Exception:
                pass
        # Employer-site destinations feed the ATS overflow queue so direct-company workers can
        # apply through the employer's ATS (mirrors the Indeed offsite handling).
        if portal == "simplyhired" and offsite_url:
            try:
                from core.platforms.ats.overflow import record_overflow_url

                record_overflow_url("simplyhired", job_title, company, offsite_url)
            except Exception:
                pass
        result = {
            "status": "skipped",
            "reason": "unavailable_offsite_ats",
            "url": url,
            "portal_click": label,
        }
        if offsite_url:
            result["offsite_url"] = offsite_url
        return result

    logger.info("%s handoff -> %s", portal, target.url[:90])
    result = indeed_apply(
        target,
        target.url,
        answer_bank,
        profile,
        send=send,
        assisted=assisted,
        answers_path=answers_path,
        max_steps=max_steps,
        never_skip=never_skip,
        csv_path=csv_path,
        job_title=job_title,
        company=company,
        listing_url=listing_url or url,
        pre_submit_check=pre_submit_check,
    )
    _preserve_ambiguous_submit(result)
    result.setdefault("portal", portal)
    result["portal_click"] = label
    return result
