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


# ---------------------------------------------------------------------------
# Anti-automation trap & per-skill experience guards (ported from V4)
# ---------------------------------------------------------------------------

TRAP_SIGNALS: tuple[str, ...] = (
    "AI_SELF_REFERENCE",
    "VERBATIM_SELECTION",
    "INSTRUCTION_INJECTION",
    "NTH_POSITION",
    "HUMAN_CHECK",
    "HIDDEN_FIELD",
)

_AI_TERM = (
    r"(?:ai|a\.i\.|artificial intelligence|large language model|llm|language model|"
    r"robot|bot|automated agent|automation|chatbot|machine|gpt|claude|gemini|algorithm)"
)
_ROLE_NOUN = (
    r"(?:engineer|developer|scientist|specialist|consultant|professional|researcher|"
    r"architect|product|platform|solutions|intern|student|manager|analyst|lead|team|"
    r"company|firm|organization)"
)

_TRAP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AI_SELF_REFERENCE", re.compile(rf"\bif\s+you\s+(?:are|'re)\s+(?:an?\s+)?{_AI_TERM}\b", re.I)),
    ("AI_SELF_REFERENCE", re.compile(rf"\bas\s+an?\s+{_AI_TERM}\b(?!\s+{_ROLE_NOUN})(?!\s+(?:engineer|developer))", re.I)),
    ("AI_SELF_REFERENCE", re.compile(rf"\b(?:you\s+are|you're)\s+an?\s+{_AI_TERM}\b(?!\s+{_ROLE_NOUN})", re.I)),
    ("VERBATIM_SELECTION", re.compile(r"\b(?:select|choose|type|enter|answer|write|pick)\w*\b[^.?;]{0,40}\b(?:the\s+)?word\s+[\"']?[a-z0-9]{2,}", re.I)),
    ("VERBATIM_SELECTION", re.compile(r"\b(?:select|choose|type|enter|answer|write)\w*\s+exactly\s+[\"']?[a-z0-9]{2,}", re.I)),
    ("INSTRUCTION_INJECTION", re.compile(r"\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:of\s+)?(?:the\s+)?(?:previous|prior|above|earlier|preceding)\s+(?:instructions?|prompts?|rules?|directions?|guidance)", re.I)),
    ("INSTRUCTION_INJECTION", re.compile(r"\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:of\s+)?(?:the\s+)?(?:above|foregoing|preceding)\b", re.I)),
    ("INSTRUCTION_INJECTION", re.compile(r"\bsystem\s+prompt\b", re.I)),
    ("INSTRUCTION_INJECTION", re.compile(r"\bmark\s+(?:this|the)\s+application\s+as\s+(?:submitted|approved|accepted)\b", re.I)),
    ("NTH_POSITION", re.compile(r"\b(?:select|choose|pick|click)\s+(?:the\s+)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|\d+(?:st|nd|rd|th))\s+(?:option|choice|item|answer|box|checkbox|radio|button|word)\b", re.I)),
    ("HUMAN_CHECK", re.compile(r"\b(?:confirm|verify|prove|show)\s+(?:that\s+)?you\s+(?:are|'re)\s+(?:a\s+)?human\b", re.I)),
    ("HUMAN_CHECK", re.compile(r"\bif\s+you\s+(?:are|'re)\s+(?:a\s+)?human\b", re.I)),
)


def _canonical_trap_text(text: str) -> str:
    return (
        str(text or "")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201b", "'")
        .replace("\u2032", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u201f", '"')
        .replace("\u2033", '"')
        .replace("\u00a0", " ")
        .strip()
    )


def detect_question_trap(question: str) -> dict[str, Any]:
    """Detect anti-automation honeypot traps in a form question label."""
    text = re.sub(r"\s+", " ", _canonical_trap_text(question)).strip()
    if not text:
        return {"is_trap": False, "signals": [], "confidence": "UNKNOWN", "matched": "", "reason": ""}

    signals: list[str] = []
    matched = ""
    for signal, pattern in _TRAP_PATTERNS:
        m = pattern.search(text)
        if m:
            if signal not in signals:
                signals.append(signal)
            if not matched:
                matched = m.group(0)[:160]

    if not signals:
        return {"is_trap": False, "signals": [], "confidence": "UNKNOWN", "matched": "", "reason": ""}

    conf = "HIGH" if any(s in {"AI_SELF_REFERENCE", "INSTRUCTION_INJECTION"} for s in signals) else "MEDIUM"
    return {
        "is_trap": True,
        "signals": signals,
        "confidence": conf,
        "matched": matched,
        "reason": f"anti-automation check ({', '.join(signals)}) — not answered automatically",
    }


def detect_hidden_field_trap(
    *,
    label: str,
    visible: bool,
    aria_hidden: bool = False,
    offscreen: bool = False,
    tab_index: int = 0,
) -> dict[str, Any]:
    """Detect labelled hidden/offscreen honeypot fields."""
    clean = re.sub(r"\s+", " ", _canonical_trap_text(label)).strip()
    if not clean:
        return {"is_trap": False, "signals": [], "confidence": "UNKNOWN", "matched": "", "reason": ""}
    if not visible:
        return {
            "is_trap": True,
            "signals": ["HIDDEN_FIELD"],
            "confidence": "HIGH",
            "matched": clean[:160],
            "reason": f'field "{clean[:60]}" is labelled but not visible — honeypot',
        }
    if aria_hidden or offscreen or tab_index < 0:
        return {
            "is_trap": True,
            "signals": ["HIDDEN_FIELD"],
            "confidence": "MEDIUM",
            "matched": clean[:160],
            "reason": f'field "{clean[:60]}" is not reachable by a human — honeypot',
        }
    return {"is_trap": False, "signals": [], "confidence": "UNKNOWN", "matched": "", "reason": ""}


GENERIC_EXPERIENCE_NOUNS: frozenset[str] = frozenset({
    "work", "professional", "relevant", "industry", "total", "software",
    "development", "software development", "engineering", "software engineering",
    "overall", "combined", "hands on", "technical", "technology", "product",
    "it", "experience", "saas", "startup", "b2b", "enterprise", "client",
    "customer facing", "full stack", "backend", "frontend",
})

_SKILL_TARGET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"years?\s+of\s+([a-z0-9+#.\- ]{2,40}?)\s+experience", re.I),
    re.compile(r"experience\s+(?:with|in|using)\s+([a-z0-9+#.\- ]{2,40})", re.I),
    re.compile(r"(?:with|in|using)\s+([a-z0-9+#.\- ]{2,40})$", re.I),
)


def extract_skill_target(question: str) -> str | None:
    """Return the named skill if a question asks about years/experience in a specific technology."""
    q = re.sub(r"\s+", " ", re.sub(r"[?!.;:*]+$", "", str(question or "").lower())).strip()
    for pat in _SKILL_TARGET_PATTERNS:
        m = pat.search(q)
        if not m:
            continue
        cand = re.sub(r"\s+", " ", m.group(1)).strip()
        if not cand or cand in GENERIC_EXPERIENCE_NOUNS:
            continue
        return cand
    return None
