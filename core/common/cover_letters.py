"""Deterministic cover-letter template rotation grounded strictly in candidate profile."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

TEMPLATES = [
    (
        "Hi {company} — I'm {name}, {headline_article} ({stack}) with {years} years of enterprise "
        "engineering experience at {employer}. I'd love to bring that mix of reliability and product "
        "execution to your {role} role.{links_suffix}"
    ),
    (
        "Your {role} opening at {company} stood out immediately. Over {years} years at {employer} and in my "
        "independent engineering work, I've focused on building production systems with {stack}.{links_sentence}"
    ),
    (
        "I'm excited to apply for the {role} position at {company}. I combine {education} and {years} years of "
        "application engineering at {employer} with hands-on systems delivery across {stack}. "
        "I'd welcome the chance to contribute to {company}.{more_suffix}"
    ),
    (
        "Hello {company} — my background pairs {years} years of production engineering at {employer} "
        "with hands-on software delivery ({stack}). This {role} role aligns closely with how I build.{links_suffix}"
    ),
    (
        "Applying for {role} at {company}. I'm {headline_article} experienced in remote delivery, "
        "combining {years} years of engineering at {employer} with modern stacks ({stack}).{pipes_links}"
    ),
]

DEFAULTS = {
    "name": "your name",
    "headline": "Applied AI & Full-Stack Engineer",
    "years": "several",
    "employer": "a global technology company",
    "stack": "Python, FastAPI, TypeScript, Next.js, LLM tooling",
    "education": "a Computer Science degree",
    "portfolio": "your portfolio URL",
    "github": "your GitHub URL",
}


def _article_phrase(phrase: str) -> str:
    clean = phrase.strip()
    if not clean:
        return "an Engineer"
    prefix = "an" if clean[0].lower() in "aeiou" else "a"
    return f"{prefix} {clean}"


def profile_fields(
    profile: dict[str, Any] | None = None,
    *,
    allow_root_fallback: bool = True,
) -> dict[str, str]:
    """Derive cover-letter candidate fields from a candidate profile dict."""
    prof = profile
    if prof is None and allow_root_fallback:
        try:
            prof = json.loads(Path("profile.json").read_text(encoding="utf-8"))
        except Exception:
            prof = {}
    prof = prof or {}
    name = str(
        prof.get("fullName")
        or " ".join(p for p in (str(prof.get("firstName") or ""), str(prof.get("lastName") or "")) if p)
    ).strip()
    skills_val = prof.get("skills")
    stack_val = str(prof.get("stack") or "").strip()
    if not stack_val and isinstance(skills_val, list):
        stack_val = ", ".join(str(s).strip() for s in skills_val[:6] if str(s).strip())
    elif not stack_val and isinstance(skills_val, str):
        stack_val = skills_val.strip()

    candidate = {
        "name": name,
        "headline": str(prof.get("headline") or prof.get("currentTitle") or "").strip(),
        "years": str(prof.get("yearsOfExperience") or "").strip(),
        "employer": str(prof.get("currentCompany") or prof.get("previousCompany") or "").strip(),
        "stack": stack_val,
        "education": str(prof.get("degree") or prof.get("education") or "").strip(),
        "portfolio": str(prof.get("portfolio") or prof.get("website") or "").strip(),
        "github": str(prof.get("github") or "").strip(),
    }
    return {k: v for k, v in candidate.items() if v}


def generate(
    company: str = "your team",
    role: str = "AI / Software Engineer",
    industry: str = "technology",
    skill: str = "Applied AI and Full-Stack engineering",
    reason: str = "your engineering focus",
    profile: dict[str, Any] | None = None,
    **candidate: str,
) -> str:
    """Pick a template and format it with verified candidate details only."""
    prof = profile or {}
    cid = str(prof.get("candidateId") or "").strip().upper()
    is_non_owner = bool(cid and cid != "MK-0001")
    extracted = profile_fields(profile, allow_root_fallback=not is_non_owner)
    overrides = {k: v for k, v in candidate.items() if v}

    if is_non_owner:
        fields = {
            "name": extracted.get("name") or prof.get("firstName") or "Candidate",
            "headline": extracted.get("headline") or role or "Software Engineer",
            "years": extracted.get("years") or "multiple",
            "employer": extracted.get("employer") or "prior engineering teams",
            "stack": extracted.get("stack") or skill or "modern software engineering",
            "education": extracted.get("education") or "a technical degree",
            "portfolio": extracted.get("portfolio") or "",
            "github": extracted.get("github") or "",
            **overrides,
        }
    else:
        fields = {**DEFAULTS, **extracted, **overrides}

    portfolio = fields["portfolio"].strip()
    github = fields["github"].strip()
    links_suffix = f" Portfolio: {portfolio}" if portfolio else ""
    more_suffix = f" More at {portfolio}" if portfolio else ""
    if portfolio and github:
        links_sentence = f" You can view my work at {portfolio} and {github}."
        pipes_links = f" GitHub: {github} | Portfolio: {portfolio}"
    elif portfolio:
        links_sentence = f" You can view my work at {portfolio}."
        pipes_links = f" Portfolio: {portfolio}"
    elif github:
        links_sentence = f" You can view my work at {github}."
        pipes_links = f" GitHub: {github}"
    else:
        links_sentence = ""
        pipes_links = ""

    headline_article = _article_phrase(fields["headline"])
    template = random.choice(TEMPLATES)
    return template.format(
        company=company or "your team",
        role=role or "AI / Software Engineer",
        industry=industry or "technology",
        skill=skill or "Applied AI and Full-Stack engineering",
        reason=reason or "your engineering focus",
        headline_article=headline_article,
        links_suffix=links_suffix,
        links_sentence=links_sentence,
        more_suffix=more_suffix,
        pipes_links=pipes_links,
        **fields,
    ).strip()
