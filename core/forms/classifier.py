"""Deterministic field classifier: maps snapshot controls to canonical answer keys.

Rules only — no model calls, no fabrication. Unknown or sensitive controls are marked for
candidate review instead of being guessed.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

CANONICAL_KEYS: tuple[str, ...] = (
    "full_name",
    "first_name",
    "last_name",
    "email",
    "phone",
    "address",
    "location",
    "country",
    "experience",
    "education",
    "skills",
    "linkedin",
    "github",
    "portfolio",
    "resume",
    "salary",
    "notice_period",
    "sponsorship",
    "work_authorization",
    "consent",
    "custom_question",
)

# Fields that must never be auto-answered without candidate-verified data.
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {"salary", "notice_period", "sponsorship", "work_authorization", "consent", "custom_question"}
)

_RULES: tuple[tuple[str, re.Pattern[str], float], ...] = (
    ("resume", re.compile(r"\b(resume|cv|curriculum vitae|upload.*(file|pdf|doc))\b", re.I), 0.95),
    ("linkedin", re.compile(r"linked[ -]?in", re.I), 0.95),
    ("github", re.compile(r"\bgit[ -]?hub\b", re.I), 0.95),
    ("portfolio", re.compile(r"\b(portfolio|personal website|website url|blog)\b", re.I), 0.9),
    ("email", re.compile(r"\b(e[- ]?mail)\b", re.I), 0.95),
    ("phone", re.compile(r"\b(phone|mobile|telephone|contact number|whatsapp)\b", re.I), 0.95),
    ("first_name", re.compile(r"\b(first|given)[ _-]?name\b|\bfname\b", re.I), 0.95),
    ("last_name", re.compile(r"\b(last|family|sur)[ _-]?name\b|\blname\b", re.I), 0.95),
    ("full_name", re.compile(r"\b(full[ _-]?name|your name|legal name|candidate name)\b", re.I), 0.9),
    ("work_authorization", re.compile(r"\b(authori[sz]ed to work|work authori[sz]ation|legally (allowed|eligible) to work|right to work)\b", re.I), 0.95),
    ("sponsorship", re.compile(r"\b(visa|sponsorship|sponsor)\b", re.I), 0.95),
    ("notice_period", re.compile(r"\b(notice period|how soon can you start|availability to start|start date availability|serving notice)\b", re.I), 0.95),
    ("salary", re.compile(r"\b(salary|compensation|expected pay|expected ctc|day rate|hourly rate)\b", re.I), 0.9),
    ("consent", re.compile(r"\b(consent|privacy policy|terms and conditions|i agree|gdpr|acknowledg)\b", re.I), 0.85),
    ("education", re.compile(r"\b(education|degree|university|college|qualification|graduate)\b", re.I), 0.85),
    ("experience", re.compile(r"\b(years of experience|total experience|experience|work history)\b", re.I), 0.8),
    ("skills", re.compile(r"\b(skills|technologies|tech stack|proficienc)\b", re.I), 0.8),
    ("country", re.compile(r"\b(country|nation)\b", re.I), 0.85),
    ("location", re.compile(r"\b(location|city|current city|where are you based|residence|address city)\b", re.I), 0.8),
    ("address", re.compile(r"\b(address|street|postal|zip|pin ?code)\b", re.I), 0.8),
)

_AUTOCOMPLETE_HINTS: dict[str, tuple[str, float]] = {
    "name": ("full_name", 0.95),
    "given-name": ("first_name", 0.98),
    "family-name": ("last_name", 0.98),
    "email": ("email", 0.98),
    "tel": ("phone", 0.98),
    "street-address": ("address", 0.95),
    "address-level2": ("location", 0.9),
    "country": ("country", 0.95),
    "country-name": ("country", 0.95),
    "organization": ("custom_question", 0.5),
}

_TYPE_HINTS: dict[str, tuple[str, float]] = {
    "email": ("email", 0.98),
    "tel": ("phone", 0.98),
    "file": ("resume", 0.7),
    "date": ("custom_question", 0.3),
}


@dataclass
class Classification:
    canonical_key: str
    confidence: float
    reason: str
    sensitive: bool = False
    needs_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def classify_field(element: Any) -> Classification:
    """Classify one ``ElementSnapshot`` (or dict) into a canonical answer key."""
    get = (lambda k, d="": getattr(element, k, d)) if not isinstance(element, dict) else (lambda k, d="": element.get(k, d))
    autocomplete = _norm(get("autocomplete")).split(" ")[0].lower()
    if autocomplete in _AUTOCOMPLETE_HINTS:
        key, conf = _AUTOCOMPLETE_HINTS[autocomplete]
        return _finalize(key, conf, f"autocomplete:{autocomplete}")
    ftype = _norm(get("field_type")).lower()
    if ftype in _TYPE_HINTS and _TYPE_HINTS[ftype][0] != "custom_question":
        key, conf = _TYPE_HINTS[ftype]
        return _finalize(key, conf, f"type:{ftype}")
    raw_haystack = " | ".join([_norm(get("label")), _norm(get("name")), _norm(get("placeholder")), _norm(get("html_id")), _norm(get("name_attr"))])
    haystack = re.sub(r"([a-z])([A-Z])", r"\1 \2", raw_haystack.replace("_", " "))
    if haystack.strip(" |"):
        for key, pattern, conf in _RULES:
            m = pattern.search(haystack)
            if m:
                return _finalize(key, conf, f"label:{m.group(0).lower()}")
    if ftype in _TYPE_HINTS:
        key, conf = _TYPE_HINTS[ftype]
        return _finalize(key, conf, f"type:{ftype}")
    if not haystack.strip(" |"):
        return _finalize("custom_question", 0.0, "no_signal")
    return _finalize("custom_question", 0.2, "unmatched")


def _finalize(key: str, confidence: float, reason: str) -> Classification:
    return Classification(
        canonical_key=key,
        confidence=round(float(confidence), 3),
        reason=reason,
        sensitive=key in SENSITIVE_KEYS,
        needs_review=(key == "custom_question" or confidence < 0.6),
    )


def classify_snapshot(snapshot: Any) -> list[dict[str, Any]]:
    """Classify every element in a FormSnapshot; returns serializable rows."""
    rows: list[dict[str, Any]] = []
    for el in getattr(snapshot, "elements", []) or []:
        if not getattr(el, "visible", True) or not getattr(el, "enabled", True):
            continue
        if str(getattr(el, "role", "")).lower() in {"button", "link"}:
            continue
        if str(getattr(el, "field_type", "")).lower() == "hidden" or str(getattr(el, "tag", "")).lower() == "input" and str(getattr(el, "field_type", "")).lower() == "hidden":
            continue
        cls = classify_field(el)
        rows.append({"ref": el.ref, "role": el.role, "label": el.label or el.name, "required": el.required, **cls.to_dict()})
    return rows
