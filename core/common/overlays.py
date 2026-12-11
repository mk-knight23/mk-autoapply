"""Dismiss cookie-consent and similar blocking overlays.

Measured failure: ATS runs were dying on the first job of every attempt with
`div[role="dialog"][data-ui="cookie-consent"] ... intercepts pointer events`.
A consent banner covering the page makes every click fail, and the driver reports it
as a job failure — so an entire 100-application run produced one error per attempt.

This runs before filling and before any submit click.
"""

from __future__ import annotations

from playwright.sync_api import Page

# Buttons that dismiss consent, most specific first.
CONSENT_TEXTS = (
    "accept all", "accept all cookies", "allow all", "i accept", "accept",
    "agree", "i agree", "got it", "understood", "ok", "okay",
    "reject all", "decline", "deny", "close",
)

CONSENT_SELECTORS = (
    '[data-ui="cookie-consent"] button',
    '[id*="cookie" i] button',
    '[class*="cookie" i] button',
    '[aria-label*="cookie" i] button',
    '[role="dialog"] button',
)


def dismiss_cookie_consent(page: Page, max_rounds: int = 2) -> bool:
    """Try to clear a blocking consent overlay. Returns True if something was clicked.

    Deliberately conservative: it only clicks buttons whose text matches a known
    consent/close label, and it never touches a CAPTCHA or a login prompt.
    """
    clicked_any = False
    for _ in range(max_rounds):
        found = False
        for selector in CONSENT_SELECTORS:
            try:
                buttons = page.locator(selector)
                count = min(buttons.count(), 12)
            except Exception:
                continue
            for i in range(count):
                btn = buttons.nth(i)
                try:
                    if not btn.is_visible(timeout=400):
                        continue
                    label = (btn.inner_text(timeout=400) or "").strip().lower()
                except Exception:
                    continue
                if not label:
                    continue
                if not any(label == t or label.startswith(t) for t in CONSENT_TEXTS):
                    continue
                try:
                    btn.click(timeout=1500)
                    page.wait_for_timeout(400)
                    found = clicked_any = True
                    break
                except Exception:
                    continue
            if found:
                break
        if not found:
            break

    if clicked_any:
        # Some banners leave an inert overlay element behind after dismissal.
        try:
            page.evaluate(
                "() => document.querySelectorAll('[data-ui=\"cookie-consent\"], "
                "[id*=\"cookie-consent\" i]').forEach(el => {"
                "  if (el.offsetHeight) el.style.display = 'none'; })"
            )
        except Exception:
            pass
    return clicked_any
