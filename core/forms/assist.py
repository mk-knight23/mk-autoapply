"""Semantic classification-assisted field labels (P3, behind ``MK_SEMANTIC_FILL=1``).

When the shared filler cannot read a label for a control (label-less custom widgets,
react-select comboboxes, div-based forms), this module maps the control to its snapshot
element, asks the deterministic classifier for a canonical key, and returns the canonical
question phrase for that key. The phrase is then resolved through the **existing**
``resolve_field_answer`` pipeline (profile / verified answer bank / policy / guards) — this
module never produces an answer value and never fabricates candidate data.

Safety rules:
  * only confident classifications (>= 0.75) with a concrete canonical key are used;
    ``custom_question`` / ``needs_review`` fields are left untouched;
  * the snapshot must be valid, the element must be visible/enabled, and the DOM index
    must still point at an element with the same tag (guards against DOM mutation);
  * synthetic labels are never recorded as unknown questions (the filler skips silently);
  * flag off (default) → the filler behaves exactly as before.
"""

from __future__ import annotations

import os
from typing import Any

ENV_FLAG = "MK_SEMANTIC_FILL"
MIN_CONFIDENCE = 0.75

# Must match the node selector in core.forms.snapshot.SNAPSHOT_JS so DOM indexes line up.
SNAPSHOT_NODE_SELECTOR = (
    'input:not([type="hidden"]), select, textarea, button, '
    '[role="combobox"], [role="textbox"], [role="checkbox"], [role="radio"], '
    '[role="button"], [role="listbox"], [contenteditable="true"]'
)
ELEMENT_INDEX_JS = (
    "(el) => Array.prototype.indexOf.call("
    f"document.querySelectorAll({SNAPSHOT_NODE_SELECTOR!r}), el)"
)

# Canonical key -> question phrasing understood by the existing resolver
# (verified against core.common.form_filler.resolve_field_answer in tests).
CANONICAL_QUESTION: dict[str, str] = {
    "full_name": "Full name",
    "first_name": "First name",
    "last_name": "Last name",
    "email": "Email address",
    "phone": "Phone number",
    "address": "Street address",
    "location": "Current location",
    "country": "Country",
    "experience": "Years of experience",
    "education": "Degree",
    "skills": "Programming languages",
    "linkedin": "LinkedIn profile URL",
    "github": "GitHub profile URL",
    "portfolio": "Portfolio website URL",
    "salary": "Expected salary",
    "notice_period": "Notice period",
    "sponsorship": "Do you require visa sponsorship?",
    "work_authorization": "Are you authorized to work in this country?",
    "consent": "I consent to the privacy policy",
}


def semantic_fill_enabled() -> bool:
    return os.environ.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def element_index(field: Any) -> int | None:
    """DOM index of a locator among snapshot candidate nodes (None when unavailable)."""
    try:
        idx = field.evaluate(ELEMENT_INDEX_JS)
        if idx is None:
            return None
        idx = int(idx)
        return idx if idx >= 0 else None
    except Exception:
        return None


def element_for(snapshot: Any, field: Any) -> Any | None:
    """Resolve the snapshot element matching a live locator, verifying it is still the same."""
    if snapshot is None:
        return None
    if not getattr(snapshot, "valid", True):
        return None
    idx = element_index(field)
    if idx is None:
        return None
    elements = getattr(snapshot, "elements", None) or []
    if idx >= len(elements):
        return None
    el = elements[idx]
    if not getattr(el, "visible", True) or not getattr(el, "enabled", True):
        return None
    try:
        is_top = bool(field.evaluate("el => window === window.top"))
        tag = str(field.evaluate("el => (el.tagName || '').toLowerCase()") or "").lower()
    except Exception:
        return None
    if not is_top or not tag or not getattr(el, "tag", "") or tag != str(el.tag).lower():
        return None  # iframe element or DOM shifted since the top-level snapshot was taken
    return el


def canonical_key_for(snapshot: Any, field: Any, *, min_confidence: float = MIN_CONFIDENCE) -> str | None:
    el = element_for(snapshot, field)
    if el is None:
        return None
    try:
        from core.forms.classifier import classify_field

        cls = classify_field(el)
    except Exception:
        return None
    key = str(getattr(cls, "canonical_key", "") or "")
    if not key or key == "custom_question":
        return None
    if getattr(cls, "needs_review", False):
        return None
    if float(getattr(cls, "confidence", 0.0) or 0.0) < float(min_confidence):
        return None
    return key if key in CANONICAL_QUESTION else None


def question_for(snapshot: Any, field: Any, *, min_confidence: float = MIN_CONFIDENCE) -> str | None:
    """Return the canonical question phrase for a label-less control, or None."""
    key = canonical_key_for(snapshot, field, min_confidence=min_confidence)
    if not key:
        return None
    return CANONICAL_QUESTION.get(key)


def _technical_identifiers(el: Any) -> set[str]:
    out: set[str] = set()
    for attr in ("html_id", "name_attr", "name"):
        val = str(getattr(el, attr, "") or "").strip().lower()
        if val:
            out.add(val)
    return out


def should_assist(snapshot: Any, field: Any, existing_label: str = "",
                  *, min_confidence: float = MIN_CONFIDENCE) -> bool:
    """True only for controls whose own label is missing or just a technical identifier.

    Controls that already expose a readable label keep the existing extraction pipeline
    (assist must not override real labels). Requires a confident canonical classification.
    """
    el = element_for(snapshot, field)
    if el is None:
        return False
    low = (existing_label or "").strip().lower()
    if low and low not in _technical_identifiers(el):
        return False  # a readable label already exists — keep the existing pipeline
    return canonical_key_for(snapshot, field, min_confidence=min_confidence) is not None
