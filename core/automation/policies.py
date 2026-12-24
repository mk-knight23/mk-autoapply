"""Fallback/route policies for automation engine selection."""

from __future__ import annotations

from core.automation.capabilities import EVASION_CATEGORIES

# Reasons a fallback is refused outright.
NON_FALLBACK_CATEGORIES = frozenset(EVASION_CATEGORIES | {"after_submit_intent", "irreversible"})


def is_evasion_category(error_category: str) -> bool:
    return str(error_category or "").strip().lower() in EVASION_CATEGORIES


def may_fallback(error_category: str, *, irreversible: bool = False) -> tuple[bool, str]:
    """Only safe, pre-irreversible failures may switch engines."""
    if irreversible:
        return False, "irreversible_step: no engine switch after an irreversible action"
    cat = str(error_category or "").strip().lower()
    if cat in EVASION_CATEGORIES:
        return False, f"restriction_category:{cat} — never switch engines to bypass a site restriction"
    return True, "allowed"
