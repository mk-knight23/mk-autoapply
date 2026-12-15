"""Simple keyword target-role filter.

The campaign brief is explicit: filter by *selected role titles*, not by a score. A title
either belongs to the target role set or it does not — there is no percentage.

Matching is deliberately dumb:
  1. a configured role phrase (or a known synonym) appears in the title, or
  2. the title carries an unambiguous AI token (``AI``, ``ML``, ``LLM``, ``GenAI`` …).

Word boundaries are used for the short tokens so "Email Marketing" does not match ``AI``
and "HTML" does not match ``ML``.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

DEFAULT_TARGET_ROLES: list[str] = [
    "AI Engineer",
    "AI Developer",
    "Applied AI Engineer",
    "Generative AI Engineer",
    "LLM Engineer",
    "Agentic AI Engineer",
    "AI Software Engineer",
    "AI Automation Engineer",
    "AI Specialist",
    "Machine Learning Engineer",
    "Prompt Engineer",
    "AI Full Stack Developer",
]

# Roles explicitly left unchecked in the brief. They are excluded only when the title
# carries no AI signal at all — "AI Software Engineer" must still match.
DEFAULT_EXCLUDED_ROLES: list[str] = [
    "Python Developer",
    "Full Stack Developer",
    "Software Engineer",
]

# Synonyms so a role phrase still matches the way boards actually write it.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "generative ai engineer": ("genai engineer", "gen ai engineer"),
    "agentic ai engineer": ("agentic engineer", "ai agent engineer"),
    "machine learning engineer": ("ml engineer", "ml ops engineer", "mlops engineer"),
    "prompt engineer": ("prompt engineering", "prompt specialist"),
    "ai full stack developer": ("ai full-stack developer", "ai fullstack developer",
                                "ai full stack engineer", "ai full-stack engineer"),
    "ai automation engineer": ("ai automation specialist", "automation ai engineer"),
}

# Unambiguous tokens that put a title in scope even when it is not a verbatim role phrase.
_AI_TOKENS: tuple[str, ...] = (
    "ai", "ml", "llm", "genai", "machine learning", "generative ai", "agentic",
    "mlops", "applied ai", "deep learning", "nlp", "computer vision",
)

_WORDY = re.compile(r"[^a-z0-9+ ]+")


def normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    return " ".join(_WORDY.sub(" ", (text or "").lower()).split())


def _phrase_hit(phrase: str, norm_title: str) -> bool:
    p = normalize(phrase)
    if not p:
        return False
    if len(p) <= 3:  # short tokens need word boundaries
        return re.search(rf"\b{re.escape(p)}\b", norm_title) is not None
    return p in norm_title


def load_target_roles(config: dict[str, Any] | None = None) -> list[str]:
    """Read ``target_roles`` from config, falling back to the twelve from the brief."""
    roles = (config or {}).get("target_roles")
    if isinstance(roles, list) and roles:
        return [str(r) for r in roles if str(r).strip()]
    return list(DEFAULT_TARGET_ROLES)


def load_excluded_roles(config: dict[str, Any] | None = None) -> list[str]:
    """Read ``excluded_roles`` from config (the unchecked roles in the brief)."""
    roles = (config or {}).get("excluded_roles")
    if isinstance(roles, list):
        return [str(r) for r in roles if str(r).strip()]
    return list(DEFAULT_EXCLUDED_ROLES)


def title_matches(title: str, roles: Iterable[str] | None = None) -> bool:
    """True when a job title belongs to the configured target roles."""
    norm = normalize(title)
    if not norm:
        return False
    role_list = list(roles) if roles else list(DEFAULT_TARGET_ROLES)
    for role in role_list:
        if _phrase_hit(role, norm):
            return True
        for syn in _SYNONYMS.get(normalize(role), ()):
            if _phrase_hit(syn, norm):
                return True
    return any(_phrase_hit(tok, norm) for tok in _AI_TOKENS)


def filter_records(records: Iterable[dict[str, Any]], roles: Iterable[str] | None = None,
                   title_key: str = "title") -> list[dict[str, Any]]:
    """Keep only records whose title belongs to a target role."""
    role_list = list(roles) if roles else list(DEFAULT_TARGET_ROLES)
    return [r for r in records if title_matches(str(r.get(title_key) or ""), role_list)]
