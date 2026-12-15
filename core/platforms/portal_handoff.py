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

from typing import Any

from playwright.sync_api import Page

from core.common.logger import get_logger
from core.common.overlays import dismiss_cookie_consent
from core.platforms.indeed.driver import (
    _await_apply_tab,
    _is_submitted_anywhere,
    apply_to_job as indeed_apply,
    extract_job_id_from_url,
)

logger = get_logger(__name__)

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
    if "smartapply" in page.url or "indeedapply" in page.url:
        return indeed_apply(page, page.url, answer_bank, profile, send=send, assisted=assisted,
                            answers_path=answers_path, max_steps=max_steps)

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

    clicked, label = _click_apply(page, portal)
    if not clicked:
        # External employer destination or an unrendered control.
        return {"status": "skipped", "reason": "portal_no_apply_control", "url": url}

    page.wait_for_timeout(3500)

    # The handoff can be a new tab or an in-place navigation.
    target = _await_apply_tab(page, timeout_s=15)
    target_url = (target.url or "").lower()
    if not any(h in target_url for h in PORTALS[portal]["handoff_hosts"]):
        # Still on the portal: the application continues on the employer's own site.
        return {
            "status": "skipped",
            "reason": "unavailable_offsite_ats",
            "url": url,
            "portal_click": label,
        }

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
    )
    result.setdefault("portal", portal)
    result["portal_click"] = label
    return result
