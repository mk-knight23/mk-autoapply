"""Deterministic refusal guards for protected screening questions.

Adapted from the guard model used by OfferOS (averatec0773/offeros,
``packages/autofill/src/guards.ts``): certain question families must never be
answered by a guess — a fuzzy bank match, a profile heuristic or generated prose.
They may only be answered from an explicit, curated entry in ``answers.json``
(or a deliberate deterministic rule in ``form_filler``).

The module is deliberately dependency-light so every driver, script and test can
import it without pulling in Playwright.
"""

from __future__ import annotations

import re
from typing import Any

from core.common.answers import normalize

# Category name -> ordered keyword/regex patterns. Order matters: the first match
# wins, so export-control comes before work authorization ("citizen of Cuba…"),
# and consent before legal declarations ("I agree to the privacy policy").
_CATEGORY_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "export_control",
        (
            re.compile(r"\bexport\s+(?:control|compliance|licen[cs]e)\b", re.I),
            re.compile(r"\bsanctions?\b|\bofac\b|\bdenied\s+part(?:y|ies)\b|\bitar\b", re.I),
            re.compile(r"\b(cuba|iran|north\s+korea|syria|crimea|donetsk|belarus)\b", re.I),
        ),
    ),
    (
        "self_identification",
        (
            re.compile(r"\b(gender|sex/gender|sex)\b", re.I),
            re.compile(r"\b(race|ethnicity|ethnic|hispanic|latino)\b", re.I),
            re.compile(r"\b(veteran|vevraa|disability|disabled)\b", re.I),
            re.compile(r"\b(sexual\s+orientation|transgender|pronouns?|self[-\s]?identif\w*)\b", re.I),
            re.compile(r"\b(demographic|date\s+of\s+birth|how\s+old\s+are\s+you)\b", re.I),
        ),
    ),
    (
        "work_authorization",
        (
            re.compile(r"\b(authori[sz]ed\s+to\s+work|authori[sz]ation\s+to\s+work|work\s+authori[sz]ation)\b", re.I),
            re.compile(r"\b(legally\s+(?:authori[sz]ed|eligible|entitled|permitted|allowed)|right\s+to\s+work)\b", re.I),
            re.compile(r"\b(eligible\s+to\s+work|eligibility\s+to\s+work|work\s+permit|work\s+eligibility)\b", re.I),
            re.compile(r"\b(sponsor(?:ship|ed|ing)?|sponsor\s+(?:a\s+)?visa|visa\s+sponsorship)\b", re.I),
            re.compile(r"\b(visa|h-?1b|green\s+card|permanent\s+resident|citizenship|citizen|employment\s+authorization)\b", re.I),
            re.compile(r"\b(security\s+clearance|clearance\s+level|active\s+clearance|ts/sci)\b", re.I),
        ),
    ),
    (
        "salary",
        (
            re.compile(r"\b(salary|compensation|remuneration|ctc|hourly\s+rate|expected\s+pay|desired\s+pay|pay\s+expectation\w*|salary\s+expectation\w*|salary\s+requirement\w*)\b", re.I),
            re.compile(r"\b(current\s+(?:salary|pay|compensation)|target\s+compensation|total\s+compensation)\b", re.I),
        ),
    ),
    (
        "consent",
        (
            re.compile(r"\b(privacy\s+(?:policy|notice|acknowledg\w*)|terms\s+of\s+(?:service|use))\b", re.I),
            re.compile(r"\b(consent|opt[-\s]?in|marketing|text\s+messages?|sms|whatsapp|retain\s+my\s+data|store\s+and\s+process)\b", re.I),
        ),
    ),
    (
        "legal_declaration",
        (
            re.compile(r"\b(certify|declare|attest|acknowledg\w*|truthful|true\s+and\s+complete)\b", re.I),
            re.compile(r"\b(arbitration|non[-\s]?compete|non[-\s]?solicitation|employment\s+agreement)\b", re.I),
            re.compile(r"\b(background\s+(?:check|investigation)|criminal\s+(?:record|history)|plagiarism|own\s+words)\b", re.I),
            re.compile(r"\b(conflict\s+of\s+interest|code\s+of\s+conduct|secondary\s+employment)\b", re.I),
        ),
    ),
)


def _clean_label(label_text: str) -> str:
    low = (label_text or "").lower()
    low = re.sub(r"\s*\((?:required|optional)\)", "", low).strip()
    return low.rstrip(" *:").strip()


def classify_question(label_text: str) -> str | None:
    """Return the protected category for a question label, or None if unprotected."""
    text = _clean_label(label_text)
    if not text:
        return None
    for category, patterns in _CATEGORY_PATTERNS:
        if any(p.search(text) for p in patterns):
            return category
    return None


def is_protected(label_text: str) -> bool:
    return classify_question(label_text) is not None


def exact_bank_lookup(label_text: str, answer_bank: dict[str, str]) -> str | None:
    """Answer-bank lookup by exact normalised key or curated intent key — never fuzzy.

    Protected questions must be answered from a curated entry the operator wrote,
    not from a lookalike key ("Do you reside in Poland?" -> "No" must never answer
    "What U.S State do you currently reside in?"). ``lookup(..., fuzzy_threshold=1.0)``
    keeps the exact + intent-canonical-key paths and disables difflib similarity.
    """
    from core.common.answers import lookup as _lookup

    clean = _clean_label(label_text)
    if not clean:
        return None
    return _lookup(clean, answer_bank or {}, fuzzy_threshold=1.0)


def protected_question_note(label_text: str) -> str:
    """Short machine-readable tag used when recording an unanswered protected question."""
    category = classify_question(label_text)
    return f"[guard:{category}]" if category else ""


def audit_protected_answer(label_text: str, answer: str | None, source: str) -> dict[str, Any]:
    """Describe how a protected question was resolved (for tests / diagnostics)."""
    return {
        "label": label_text,
        "category": classify_question(label_text),
        "answer": answer,
        "source": source,
        "guarded": classify_question(label_text) is not None,
    }
