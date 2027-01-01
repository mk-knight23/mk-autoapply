"""Posting-level eligibility scan: visa sponsorship, citizenship and clearance language.

Adapted from the eligibility-badge idea in Little AI Helper
(ritsth/job-autofill-extension): read the posting text the driver has already
fetched and classify whether the employer explicitly refuses sponsorship or
demands citizenship / a security clearance — before an attempt is spent.

Report-only by default: every scan is appended to ``logs/eligibility_scan.jsonl``
so the dashboard and the operator can see what was filtered. Set
``MK_ELIGIBILITY_SKIP=1`` to make ATS drivers skip postings whose verdict is
``no_sponsorship`` or ``citizenship_or_clearance_required``.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

# Ordered: negative sponsorship first (conservative), then citizenship/clearance,
# then an explicit offer of sponsorship.
_NEGATIVE_RES = (
    re.compile(r"\b(?:no|not|without)\s+(?:visa\s+|employment\s+|work\s+)?sponsor\w*", re.I),
    re.compile(r"\bsponsor\w*\s+(?:is\s+|are\s+)?not\s+(?:available|offered|provided)\b", re.I),
    re.compile(r"\b(?:unable|not\s+able|cannot|can\s+not|can't|will\s+not|won't|do\s+not|don't|does\s+not|doesn't)\s+(?:[a-z]+\s+){0,5}sponsor\b", re.I),
    re.compile(r"\bwithout\s+(?:requiring\s+|needing\s+)?(?:visa\s+|employment\s+)?sponsorship\b", re.I),
    re.compile(r"\bmust\s+(?:be\s+(?:legally\s+)?authori[sz]ed|have\s+(?:the\s+)?(?:unrestricted\s+)?right)\s+to\s+work\b[^.]{0,80}\bwithout\b", re.I),
    re.compile(r"\bsponsorship\s+(?:is\s+)?not\s+(?:available|provided|offered)\b", re.I),
)
_CLEARANCE_RES = (
    re.compile(r"\b(?:must\s+be\s+(?:a\s+)?(?:us|u\.s\.|united\s+states)\s+citizen|us\s+citizenship\s+(?:is\s+)?required|citizenship\s+required|u\.s\.\s+citizenship\b)", re.I),
    re.compile(r"\b(?:active\s+)?security\s+clearance\s+(?:is\s+)?required\b|\bmust\s+(?:hold|possess|have|obtain)\s+(?:an?\s+)?(?:active\s+)?(?:security\s+)?clearance\b|\bability\s+to\s+obtain\s+(?:a\s+)?(?:security\s+)?clearance\b", re.I),
    re.compile(r"\b(top\s+secret|ts/sci|secret\s+clearance|public\s+trust\s+clearance)\b", re.I),
    re.compile(r"\b(?:must\s+be\s+)?(?:a\s+)?(?:us|u\.s\.)\s+person\b|\bitar\b", re.I),
)
_POSITIVE_RES = (
    re.compile(r"\b(?:we\s+)?(?:offer|provide|can\s+sponsor|will\s+sponsor|sponsor)\s+(?:visa\s+|work\s+visa\s+|h-?1b\s+)?sponsorship\b", re.I),
    re.compile(r"\bvisa\s+sponsorship\s+(?:is\s+)?(?:available|provided|offered|supported)\b", re.I),
    re.compile(r"\bsponsorship\s+(?:is\s+)?(?:available|provided|offered)\b", re.I),
    re.compile(r"\b(?:relocation|visa)\s+(?:and\s+visa\s+)?support\b", re.I),
    re.compile(r"\b(?:we|company)\s+sponsor\w*\s+(?:work\s+)?visas?\b", re.I),
)


def _evidence(text: str, match: re.Match[str]) -> str:
    start = max(0, match.start() - 80)
    end = min(len(text), match.end() + 80)
    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    return snippet[:220]


def scan_text(text: str) -> dict[str, Any]:
    """Classify posting text into an eligibility verdict with matched evidence."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return {"verdict": "unknown", "signals": []}

    def _collect(patterns: tuple[re.Pattern[str], ...], verdict: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for rx in patterns:
            m = rx.search(clean)
            if m:
                out.append({"verdict": verdict, "match": m.group(0)[:120], "evidence": _evidence(clean, m)})
        return out

    for patterns, verdict in (
        (_NEGATIVE_RES, "no_sponsorship"),
        (_CLEARANCE_RES, "citizenship_or_clearance_required"),
        (_POSITIVE_RES, "sponsorship_offered"),
    ):
        signals = _collect(patterns, verdict)
        if signals:
            return {"verdict": verdict, "signals": signals}
    return {"verdict": "unknown", "signals": []}


def should_skip(result: dict[str, Any] | None) -> bool:
    """True only when MK_ELIGIBILITY_SKIP=1 and the verdict is a hard restriction."""
    if simple_match_enabled():
        return False
    if os.environ.get("MK_ELIGIBILITY_SKIP") != "1":
        return False
    verdict = str((result or {}).get("verdict") or "")
    return verdict in ("no_sponsorship", "citizenship_or_clearance_required")


def simple_match_enabled() -> bool:
    """Owner-requested volume mode: apply broadly with simple title matching.

    When MK_ELIGIBILITY_SIMPLE=1 (or MK_SIMPLE_MATCH=1) is set, the posting evaluator
    only rejects obviously unrelated non-technical roles; seniority, target-keyword,
    sponsorship, geography and experience heuristics no longer block an application.
    """
    raw = os.environ.get("MK_ELIGIBILITY_SIMPLE") or os.environ.get("MK_SIMPLE_MATCH") or ""
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def scan_page(
    page: Any,
    job_url: str = "",
    company: str = "",
    title: str = "",
    log_path: str | None = "logs/eligibility_scan.jsonl",
) -> dict[str, Any]:
    """Read the posting text from a Playwright page, classify it and log the result."""
    text = ""
    try:
        text = str(page.locator("body").first.inner_text(timeout=2000) or "")[:12000]
    except Exception:
        text = ""
    result = scan_text(text)
    result.update({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "url": job_url, "company": company, "title": title})
    if log_path:
        try:
            if log_path == "logs/eligibility_scan.jsonl" and os.environ.get("MK_LOG_DIR"):
                p = Path(os.environ["MK_LOG_DIR"]) / "eligibility_scan.jsonl"
            else:
                p = Path(log_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: result.get(k) for k in ("at", "url", "company", "title", "verdict", "signals")}, ensure_ascii=False) + "\n")
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------------
# Unified deterministic posting eligibility policy
# ---------------------------------------------------------------------------

_HARD_SENIORITY_RE = re.compile(
    r"\b(?:director|principal|staff|manager|head|vp|vice\s+president|chief|architect|"
    r"president|founder|co[-\s]?founder|cpto|cto|ceo|postdoctoral|postdoc|fellow|"
    r"professor|sales|marketing|recruiter|executive)\b",
    re.I,
)
_AMBIGUOUS_SENIORITY_RE = re.compile(r"\b(?:senior|sr\.?|lead)\b", re.I)
_AI_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:ai|genai|gen\s+ai|llm|ml|machine\s+learning|artificial\s+intelligence|"
    r"rag|nlp|mlops|agentic|prompt\s+engineer|llm\s+research)(?![A-Za-z0-9])",
    re.I,
)
_ENGINEERING_NOUN_RE = re.compile(
    r"\b(?:engineer|developer|specialist|scientist|researcher|architect|builder)\b",
    re.I,
)
_REQUIRED_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|in\b|with\b)?",
    re.I,
)
_US_ONLY_REMOTE_RE = re.compile(
    r"\b(?:remote\s*[-–(]*\s*(?:us|u\.s\.|usa|united\s+states)\s*(?:only)?|us[-\s]+only\s+remote|"
    r"must\s+(?:reside|be\s+(?:located|based))\s+in\s+(?:the\s+)?(?:us|u\.s\.|united\s+states)|"
    r"candidates?\s+must\s+be\s+based\s+in\s+(?:the\s+)?(?:us|u\.s\.|united\s+states))\b",
    re.I,
)
_GLOBAL_REMOTE_RE = re.compile(
    r"\b(?:worldwide|work\s+from\s+anywhere|remote\s+globally|global\s+remote|anywhere\s+in\s+the\s+world)\b",
    re.I,
)
_SIMPLE_NONTECH_RE = re.compile(
    r"\b(?:sales|marketing|recruiter|talent\s+acquisition|account\s+executive|business\s+development|"
    r"professor|postdoc(?:toral)?|warehouse|cashier|driver|nurse|teacher|attorney|lawyer|accountant|"
    r"paralegal|receptionist|barista|host(?:ess)?)\b",
    re.I,
)
_SIMPLE_TECH_RE = re.compile(
    r"\b(?:engineer|developer|programmer|software|data|cloud|devops|platform|infrastructure|support|"
    r"administrator|admin|analyst|specialist|technician|consultant|scientist|architect|ai|ml|llm|"
    r"machine\s+learning|automation|integration|etl|database|sql|python|it|information\s+technology|"
    r"system|systems|network|security|ops|operations|qa|testing)\b",
    re.I,
)


_SIMPLE_NORM_RE = re.compile(r"[^a-z0-9+ ]+")


def _simple_phrase_hit(phrase: str, norm_title: str) -> bool:
    """Word-boundary phrase match for simple-match target roles.

    A bare substring test let role "IT Operations Analyst" match "Audit Operations Lead"
    and "IT Analyst" match "Credit Analyst" — the role phrase must start and end on a word
    boundary ("credit analyst" must not match "it analyst").
    """
    norm = " ".join(_SIMPLE_NORM_RE.sub(" ", str(phrase or "").lower()).split())
    if not norm:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(norm)}(?![a-z0-9])", norm_title) is not None


def evaluate_posting_eligibility(
    title: str,
    description: str,
    *,
    profile: dict[str, Any] | None = None,
    preferences: dict[str, Any] | None = None,
    location: str = "",
    min_description_chars: int = 80,
) -> dict[str, Any]:
    """Deterministically evaluate whether a posting is eligible, needs review, or ineligible.

    Never infers work authorization from phone numbers, target markets, or a bare
    'remote' label. Missing material facts route to ``needs_review`` rather than
    auto-passing.
    """
    prof = profile or {}
    prefs = preferences or {}
    t = str(title or "").strip()
    desc = str(description or "").strip()
    loc = str(location or "").strip()

    if not t:
        return {"decision": "ineligible", "reason": "missing_title", "signals": []}

    # Simple-match volume mode: accept any technical / target-role title and skip the
    # seniority, sponsorship, geography and experience heuristics entirely.
    if simple_match_enabled():
        target_words = [
            str(r).strip().lower()
            for r in (list(prof.get("targetRoles") or []) + list(prefs.get("target_roles") or []))
            if str(r).strip()
        ]
        title_low = " ".join(_SIMPLE_NORM_RE.sub(" ", t.lower()).split())
        if any(_simple_phrase_hit(w, title_low) for w in target_words) or _SIMPLE_TECH_RE.search(t):
            return {"decision": "eligible", "reason": "eligible", "signals": ["simple_match"]}
        return {"decision": "ineligible", "reason": "outside_target_roles", "signals": [t]}

    # 1. Hard seniority / non-target role rejections (founder/CPTO, postdoc, director, etc.).
    if _HARD_SENIORITY_RE.search(t):
        return {"decision": "ineligible", "reason": "role_seniority_mismatch", "signals": [t]}

    # 2. Target role / standalone AI boundary check (never match 'email'/'railway').
    if not (_AI_WORD_RE.search(t) and _ENGINEERING_NOUN_RE.search(t)):
        return {"decision": "ineligible", "reason": "outside_target_roles", "signals": [t]}

    if len(desc) < min_description_chars:
        return {"decision": "needs_review", "reason": "missing_description", "signals": []}

    # 3. Sponsorship / citizenship / clearance check.
    sponsorship_scan = scan_text(desc)
    verdict = str(sponsorship_scan.get("verdict") or "unknown")
    requires_sponsorship = prof.get("requiresSponsorship")
    if requires_sponsorship is None:
        # Unknown work-rights requirement cannot be auto-cleared if posting restricts.
        if verdict in ("no_sponsorship", "citizenship_or_clearance_required"):
            return {"decision": "ineligible", "reason": verdict, "signals": sponsorship_scan.get("signals", [])}
    elif requires_sponsorship and verdict in ("no_sponsorship", "citizenship_or_clearance_required"):
        return {"decision": "ineligible", "reason": verdict, "signals": sponsorship_scan.get("signals", [])}

    # 4. Geographic / remote work-rights restriction check (never assume remote == global).
    combined_geo = f"{loc}\n{desc[:2500]}"
    auth_countries = {str(c).strip().lower() for c in (prof.get("authorizedCountries") or []) if str(c).strip()}
    residence = str(prof.get("country") or "").strip().lower()
    if residence:
        auth_countries.add(residence)
    us_authorized = any(c in {"us", "usa", "u.s.", "united states", "united states of america"} for c in auth_countries)
    if _US_ONLY_REMOTE_RE.search(combined_geo) and not us_authorized:
        return {"decision": "ineligible", "reason": "remote_us_only", "signals": ["us_only_restriction"]}

    # 5. Experience years check against candidate profile.
    years_raw = str(prof.get("yearsOfExperience") or "").strip()
    candidate_years: float | None = None
    if years_raw:
        try:
            candidate_years = float(years_raw)
        except ValueError:
            candidate_years = None
    req_years = [int(m.group(1)) for m in _REQUIRED_YEARS_RE.finditer(desc) if 1 <= int(m.group(1)) <= 20]
    max_req = max(req_years) if req_years else 0
    if candidate_years is not None and max_req > candidate_years + 1:
        return {
            "decision": "needs_review",
            "reason": "experience_review",
            "signals": [f"required={max_req}y", f"candidate={candidate_years}y"],
        }

    # 6. Ambiguous senior/lead titles route to review when requirements are unclear or strict.
    if _AMBIGUOUS_SENIORITY_RE.search(t):
        if not req_years or (candidate_years is not None and max_req > candidate_years):
            return {"decision": "needs_review", "reason": "ambiguous_seniority_review", "signals": [t]}

    # 7. Geography clarity check when sponsorship isn't explicitly offered and no authorized country matches.
    allowed_markets = [str(m).strip().lower() for m in (prefs.get("target_markets") or []) if str(m).strip()]
    geo_mentions = [c for c in auth_countries if re.search(rf"\b{re.escape(c)}\b", combined_geo, re.I)]
    if verdict != "sponsorship_offered" and not _GLOBAL_REMOTE_RE.search(combined_geo) and not geo_mentions:
        if auth_countries and allowed_markets:
            return {"decision": "needs_review", "reason": "location_review", "signals": []}

    return {"decision": "eligible", "reason": "eligible", "signals": []}
