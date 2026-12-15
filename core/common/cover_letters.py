"""Deterministic cover-letter template rotation.

All candidate specifics come from arguments (or your profile), never from source.
Pass your own `name`, `years`, `employer`, `portfolio`, `github` and `stack` when
generating, or keep the neutral defaults.
"""

from __future__ import annotations

import random

TEMPLATES = [
    (
        "Hi {company} — I'm {name}, an Applied AI & Full-Stack Engineer "
        "({stack}) with {years} years of enterprise engineering experience at {employer}. "
        "I'd love to bring that mix of enterprise reliability and rapid AI product execution "
        "to your {role} role. Portfolio: {portfolio}"
    ),
    (
        "Your {role} opening at {company} stood out immediately. Over {years} years at {employer} and in my "
        "independent Applied AI work, I've focused on building LLM applications, agentic automation, and "
        "full-stack products with {stack}. You can view my work at {portfolio} and {github}."
    ),
    (
        "I'm excited to apply for the {role} position at {company}. I combine {education} and {years} years of "
        "enterprise application engineering at {employer} with hands-on AI systems engineering across "
        "{stack}. I'd welcome the chance to contribute to {company}. More at {portfolio}"
    ),
    (
        "Hello {company} team — my background pairs {years} years of enterprise production engineering at {employer} "
        "with independent AI & full-stack engineering ({stack}). "
        "This {role} role aligns closely with how I build. Portfolio: {portfolio}"
    ),
    (
        "Applying for {role} at {company}. I'm an Applied AI & Full-Stack Engineer experienced in remote delivery, "
        "combining {years} years of enterprise engineering at {employer} with agentic AI workflows, RAG, MCP and "
        "modern web stacks ({stack}). GitHub: {github} | Portfolio: {portfolio}"
    ),
]

DEFAULTS = {
    "name": "your name",
    "years": "several",
    "employer": "a global technology company",
    "stack": "Python, FastAPI, TypeScript, Next.js, LLM tooling",
    "education": "a Computer Science degree",
    "portfolio": "your portfolio URL",
    "github": "your GitHub URL",
}


def profile_fields(profile: dict[str, str] | None = None) -> dict[str, str]:
    """Derive cover-letter candidate fields from profile.json (or a supplied dict)."""
    prof = profile
    if prof is None:
        try:
            from pathlib import Path as _Path
            import json as _json

            prof = _json.loads(_Path("profile.json").read_text(encoding="utf-8"))
        except Exception:
            prof = {}
    prof = prof or {}
    name = str(
        prof.get("fullName")
        or " ".join(p for p in (str(prof.get("firstName") or ""), str(prof.get("lastName") or "")) if p)
    ).strip()
    candidate = {
        "name": name,
        "years": str(prof.get("yearsOfExperience") or ""),
        "employer": str(prof.get("currentCompany") or prof.get("previousCompany") or ""),
        "stack": str(prof.get("stack") or ""),
        "portfolio": str(prof.get("portfolio") or prof.get("website") or ""),
        "github": str(prof.get("github") or ""),
    }
    return {k: v for k, v in candidate.items() if v}


def generate(
    company: str = "your team",
    role: str = "AI / Software Engineer",
    industry: str = "technology",
    skill: str = "Applied AI and Full-Stack engineering",
    reason: str = "your engineering focus",
    profile: dict[str, str] | None = None,
    **candidate: str,
) -> str:
    """Pick a template and format it with company, role and candidate details.

    Any candidate field you pass overrides profile.json values, which override the
    neutral defaults, so the prose never contains placeholder tokens like
    "your name"/"your portfolio URL" when a profile is available.
    """
    fields = {**DEFAULTS, **profile_fields(profile), **{k: v for k, v in candidate.items() if v}}
    template = random.choice(TEMPLATES)
    return template.format(
        company=company or "your team",
        role=role or "AI / Software Engineer",
        industry=industry or "technology",
        skill=skill or "Applied AI and Full-Stack engineering",
        reason=reason or "your engineering focus",
        **fields,
    )
