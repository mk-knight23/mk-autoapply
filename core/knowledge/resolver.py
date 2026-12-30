"""Candidate-isolated question taxonomy loader, quality classifier, and resolver.

Resolution hierarchy (strictly isolated per candidate, zero cross-candidate fallback):
  1. Exact / normalized match in candidate's own `answers.json`
  2. Explicit token-guarded alias rules (safe for `sensitive=True` work-auth/comp/EEO)
  3. High-confidence fuzzy match against canonical + alternative phrasings (non-sensitive only)
  4. Canonical candidate fact (`profile.json`)
  5. Deterministic derivation (location, headline, country auth, YoE, links, etc.)
  6. Grounded descriptive composition (`GROUNDED_GENERATED`, strictly from verified profile facts)
  7. Unresolved with explicit `dependency_type` (`MISSING_COMPANY_CONTEXT`, `MISSING_JOB_CONTEXT`,
     `MISSING_CANDIDATE_FACT`, `MISSING_EMPLOYMENT_DATE`, `MISSING_SKILL_EVIDENCE`,
     `MISSING_PROFESSIONAL_STORY`, `MISSING_AUTHORIZATION`, `OPTIONAL_SENSITIVE`, etc.)
"""

from __future__ import annotations

import difflib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

TAXONOMY_PATH = Path(__file__).resolve().parent / "question_taxonomy.json"

VALID_CLASSIFICATIONS = frozenset(
    {
        "VERIFIED_FACT",
        "APPROVED_ANSWER",
        "DERIVED_FACT",
        "GROUNDED_GENERATED",
        "CONTEXTUAL_TEMPLATE",
        "REQUIRES_CANDIDATE",
        "REQUIRES_AUTHORIZATION",
        "CONFLICTING",
        "UNSUPPORTED",
        "PLACEHOLDER",
        "NOT_APPLICABLE",
        "OPTIONAL_UNANSWERED",
    }
)

USABLE_TARGET_CLASSIFICATIONS = frozenset(
    {"VERIFIED_FACT", "APPROVED_ANSWER", "DERIVED_FACT", "GROUNDED_GENERATED"}
)

_NORM_RE = re.compile(r"[^a-z0-9]+")
_PLACEHOLDER_VALUES = frozenset(
    {
        "",
        "n/a",
        "na",
        "none",
        "null",
        "tbd",
        "todo",
        "unknown",
        "pending",
        "-",
        "—",
        "not applicable",
    }
)

# Explicit discriminating-token rules mapping real historical ATS phrasings to canonical IDs.
# Never uses blind fuzzy matching for sensitive categories (avoids boilerplate false positives).
_SAFE_ALIAS_RULES: dict[str, tuple[re.Pattern[str], ...]] = {
    "comp.expected_ctc_annual": (
        re.compile(r"\b(expected|desired|target)\s+(annual\s+)?(salary|ctc|compensation|pay)\b"),
        re.compile(r"\bcompensation\s+expectations?\b"),
        re.compile(r"\bsalary\s+expectations?\b"),
    ),
    "comp.current_ctc_annual": (
        re.compile(r"\bcurrent\s+(annual\s+)?(salary|ctc|compensation|pay)\b"),
    ),
    "comp.expected_hourly_rate": (
        re.compile(r"\b(expected|desired|target)?\s*hourly\s+(rate|pay|compensation)\b"),
    ),
    "comp.expected_monthly_gross": (
        re.compile(r"\bmonthly\s+(gross|salary|compensation|expectations?)\b"),
    ),
    "work_auth.us": (
        re.compile(r"\b(authori[sz]ed|eligible|right)\s+to\s+work\b.*\b(united states|u s|usa)\b"),
    ),
    "work_auth.us_now_and_future": (
        re.compile(r"\b(now or in the future|future)\b.*\bsponsorship\b.*\b(united states|u s|usa|h 1b)\b"),
        re.compile(r"\brequire\s+(employment\s+)?visa\s+sponsorship\b.*\b(united states|u s|usa)\b"),
    ),
    "work_auth.uk": (
        re.compile(r"\b(authori[sz]ed|eligible|right)\s+to\s+work\b.*\b(united kingdom|u k|uk)\b"),
    ),
    "work_auth.india": (
        re.compile(r"\b(authori[sz]ed|eligible|right)\s+to\s+work\b.*\bindia\b"),
    ),
    "work_auth.canada": (
        re.compile(r"\b(authori[sz]ed|eligible|right)\s+to\s+work\b.*\bcanada\b"),
    ),
    "work_auth.role_country_auth": (
        re.compile(r"\b(authori[sz]ed|eligible|right)\s+to\s+work\b.*\b(country in which|country where|location where)\b"),
    ),
    "work_auth.future_sponsorship_general": (
        re.compile(r"\b(require|need)\s+(visa\s+)?sponsorship\b"),
    ),
    "work_auth.current_visa_type": (
        re.compile(r"\b(current\s+visa|type of visa|visa\s+status)\b"),
    ),
    "work_auth.security_clearance_active": (
        re.compile(r"\bsecurity\s+clearance\b"),
    ),
    "work_auth.us_export_control": (
        re.compile(r"\b(export control|u s person|itar|ear)\b"),
    ),
    "availability.earliest_start_date": (
        re.compile(r"\b(when can you start|earliest.*start|preferred start date|start date|availability to start)\b"),
    ),
    "availability.notice_period": (
        re.compile(r"\bnotice\s+period\b"),
    ),
    "screening.how_did_you_hear": (
        re.compile(r"\bhow did you (hear|learn|find out) about\b"),
    ),
    "screening.previously_employed_here": (
        re.compile(r"\b(previously|former|ever)\s+(worked for|employed|employee)\b"),
    ),
    "location.full_location": (
        re.compile(r"\b(where are you (currently )?(located|based)|current location)\b"),
    ),
    "location.street_address": (
        re.compile(r"^(street\s+)?address$"),
    ),
    "location.postal_code": (
        re.compile(r"\b(postal|zip|pin)\s*code\b"),
    ),
    "location.willing_to_relocate": (
        re.compile(r"\b(willing|open)\s+to\s+relocat"),
    ),
    "location.travel_percentage": (
        re.compile(r"\b(travel|occasionally travel)\b"),
    ),
    "location.onsite_days_per_week": (
        re.compile(r"\b(in person|onsite|on site)\b.*\b(days|percent|%)\b"),
    ),
    "education.highest_degree": (
        re.compile(r"\bhighest\s+(level\s+of\s+)?(education|degree|qualification)\b"),
    ),
    "tools.english_proficiency": (
        re.compile(r"\benglish\s+(proficiency|fluency|speaking|level)\b"),
    ),
    "identity.age_18_plus": (
        re.compile(r"\b(18|eighteen)\s*(years|\+|or over|or older)\b"),
    ),
    "compliance.eeo_ethnicity": (
        re.compile(r"\b(race|ethnicity)\b"),
    ),
    "compliance.eeo_gender": (
        re.compile(r"\b(gender|sex)\b"),
    ),
    "compliance.eeo_veteran": (
        re.compile(r"\bveteran\b"),
    ),
    "compliance.eeo_disability": (
        re.compile(r"\bdisabilit"),
    ),
    "compliance.eeo_hispanic": (
        re.compile(r"\bhispanic|latino\b"),
    ),
    "compliance.eeo_sexual_orientation": (
        re.compile(r"\bsexual\s+orientation\b"),
    ),
    "compliance.conflict_of_interest": (
        re.compile(r"\b(family members?|relatives?|conflict of interest)\b"),
    ),
    "compliance.accuracy_attestation": (
        re.compile(r"\b(true and accurate|certify.*information)\b"),
    ),
    "compliance.data_privacy_consent": (
        re.compile(r"\b(processing of personal data|privacy consent|gdpr)\b"),
    ),
    "links.portfolio": (
        re.compile(r"^(portfolio|personal website|website|portfolio url)$"),
    ),
    "certs.active_certifications": (
        re.compile(r"\bcertifications?\b"),
    ),
}


def normalize_question(text: str) -> str:
    return _NORM_RE.sub(" ", (text or "").lower()).strip()


@lru_cache(maxsize=1)
def load_shared_taxonomy(path: Path | None = None) -> dict[str, Any]:
    target = path or TAXONOMY_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
        raise ValueError(f"Invalid shared question taxonomy at {target}")
    return data


@lru_cache(maxsize=1)
def _taxonomy_phrase_index() -> dict[str, dict[str, Any]]:
    """Map normalized canonical + alternative phrases to their shared question definition."""
    tax = load_shared_taxonomy()
    idx: dict[str, dict[str, Any]] = {}
    for q in tax["questions"]:
        for phr in [q.get("canonical_question", ""), *(q.get("alternative_phrasings") or [])]:
            nk = normalize_question(str(phr))
            if nk and nk not in idx:
                idx[nk] = q
    return idx


def _is_placeholder(val: Any) -> bool:
    if val is None:
        return True
    s = str(val).strip().lower()
    if s in _PLACEHOLDER_VALUES:
        return True
    if "to be confirmed" in s or "pending candidate" in s or "placeholder" in s:
        return True
    return False


def _extract_profile_fact(profile: dict[str, Any], field: str) -> Any:
    if not field:
        return None
    if field in profile and profile[field] not in (None, "", []):
        return profile[field]
    return None


def _flat_skills(profile: dict[str, Any]) -> list[str]:
    skills = profile.get("skills") or profile.get("skillsFromTeamPortfolio") or []
    if isinstance(skills, dict):
        return [str(s) for vals in skills.values() if isinstance(vals, list) for s in vals if str(s).strip()]
    if isinstance(skills, list):
        return [str(s) for s in skills if isinstance(s, (str, int, float)) and str(s).strip()]
    return []


def _build_derived_fact(q: dict[str, Any], profile: dict[str, Any]) -> tuple[str | None, str]:
    qid = str(q.get("question_id") or "")
    city = str(profile.get("city") or "").strip()
    state = str(profile.get("state") or profile.get("region") or "").strip()
    country = str(profile.get("country") or "").strip()
    full_name = str(profile.get("fullName") or profile.get("name") or "").strip()
    first = str(profile.get("firstName") or "").strip()
    last = str(profile.get("lastName") or "").strip()
    yoe = profile.get("yearsOfExperience")
    title = str(profile.get("currentTitle") or profile.get("headline") or "").strip()
    company = str(profile.get("currentCompany") or "").strip()
    prev_company = str(profile.get("previousCompany") or "").strip()
    prev_title = str(profile.get("previousTitle") or "").strip()
    headline = str(profile.get("headline") or "").strip()
    degree = str(profile.get("degree") or "").strip()
    grad_year = profile.get("graduationYear")
    edu = profile.get("education") or []
    exp = profile.get("experience") or []
    projects = profile.get("projects") or []
    tz = str(profile.get("timezone") or "").strip()
    work_pref = str(profile.get("workPreference") or "").strip()
    req_spons = profile.get("requiresSponsorship")
    curr_sal = profile.get("currentSalary")
    exp_sal = profile.get("expectedSalary")
    sal_curr = str(profile.get("salaryCurrency") or "").strip()
    linkedin = str(profile.get("linkedin") or "").strip()
    github = str(profile.get("github") or "").strip()
    portfolio = str(profile.get("portfolio") or profile.get("website") or "").strip()
    flat_sk = _flat_skills(profile)

    simple_map: dict[str, tuple[str | None, str]] = {
        "identity.full_name": (full_name or None, "profile.fullName"),
        "identity.first_name": (first or None, "profile.firstName"),
        "identity.last_name": (last or None, "profile.lastName"),
        "location.city": (city or None, "profile.city"),
        "location.state": (state or None, "profile.state"),
        "location.country": (country or None, "profile.country"),
        "location.full_location": (", ".join(p for p in (city, state, country) if p) or None, "profile.{city,state,country}"),
        "location.city_state": (", ".join(p for p in (city, state) if p) or None, "profile.{city,state}"),
        "location.timezone": (tz or None, "profile.timezone"),
        "location.preferred_work_location": (work_pref or None, "profile.workPreference"),
        "location.work_arrangement": (work_pref or None, "profile.workPreference"),
        "background.headline": (headline or (f"{title} at {company}" if title and company else title) or None, "profile.headline"),
        "background.current_focus": (title or None, "profile.currentTitle"),
        "background.tools_mastery_summary": (", ".join(flat_sk[:12]) or None, "profile.skills"),
        "tools.top_skills_list": (", ".join(flat_sk[:10]) or None, "profile.skills"),
        "employment.current_company": (company or None, "profile.currentCompany"),
        "employment.current_title": (title or None, "profile.currentTitle"),
        "employment.currently_employed": ("Yes" if company else None, "profile.currentCompany"),
        "employment.previous_company_1": (prev_company or None, "profile.previousCompany"),
        "employment.previous_title_1": (prev_title or None, "profile.previousTitle"),
        "education.highest_degree": (degree or None, "profile.degree"),
        "education.degree_title": (degree or None, "profile.degree"),
        "education.graduation_year": (str(grad_year) if grad_year not in (None, "") else None, "profile.graduationYear"),
        "experience.total_years": (str(yoe) if yoe not in (None, "") else None, "profile.yearsOfExperience"),
        "work_auth.country_residence": (f"Yes — authorized to work in {country}." if country else None, "profile.country"),
        "work_auth.india": ("Yes" if country.lower() == "india" else ("No" if country else None), "profile.country"),
        "work_auth.us": ("Yes" if country.lower() in {"united states", "usa", "us"} else ("No" if country else None), "profile.country"),
        "work_auth.future_sponsorship_general": ("Yes" if req_spons is True else ("No" if req_spons is False else None), "profile.requiresSponsorship"),
        "work_auth.tax_residency": (country or None, "profile.country"),
        "comp.current_ctc_annual": (f"{curr_sal} {sal_curr}".strip() if curr_sal else None, "profile.currentSalary"),
        "comp.expected_ctc_annual": (f"{exp_sal} {sal_curr}".strip() if exp_sal else None, "profile.expectedSalary"),
        "comp.salary_currency": (sal_curr or None, "profile.salaryCurrency"),
        "links.linkedin": (linkedin or None, "profile.linkedin"),
        "links.github": (github or None, "profile.github"),
        "links.portfolio": (portfolio or None, "profile.portfolio"),
        "links.resume_upload": (str(profile.get("resumePath") or "") or None, "profile.resumePath"),
    }
    if qid in simple_map and simple_map[qid][0]:
        return simple_map[qid][0], simple_map[qid][1]

    if qid == "employment.current_start_date" and isinstance(exp, list) and exp and isinstance(exp[0], dict):
        sd = exp[0].get("startDate") or exp[0].get("start") or exp[0].get("dates")
        if sd:
            return str(sd), "profile.experience[0]"
    if qid == "education.institution_name" and isinstance(edu, list) and edu and isinstance(edu[0], dict):
        inst = edu[0].get("institution") or edu[0].get("school")
        if inst:
            return str(inst), "profile.education[0].institution"
    if qid == "education.major_field" and isinstance(edu, list) and edu and isinstance(edu[0], dict):
        fld = edu[0].get("field") or edu[0].get("major")
        if fld:
            return str(fld), "profile.education[0].field"
    if qid == "projects.flagship_project" and isinstance(projects, list) and projects:
        p0 = projects[0]
        if isinstance(p0, dict):
            nm = p0.get("name") or p0.get("title") or ""
            desc = p0.get("description") or p0.get("summary") or ""
            if nm:
                return f"{nm}: {desc}".strip(": "), "profile.projects[0]"
        elif isinstance(p0, str) and p0.strip():
            return p0.strip(), "profile.projects[0]"
    return None, ""


def _build_grounded_generated(q: dict[str, Any], profile: dict[str, Any]) -> tuple[str | None, str]:
    """Compose strictly fact-grounded descriptive answers without inventing stories or metrics."""
    qid = str(q.get("question_id") or "")
    title = str(profile.get("currentTitle") or profile.get("headline") or "").strip()
    company = str(profile.get("currentCompany") or "").strip()
    yoe = str(profile.get("yearsOfExperience") or "").strip()
    country = str(profile.get("country") or "").strip()
    city = str(profile.get("city") or "").strip()
    skills = _flat_skills(profile)[:8]
    work_pref = str(profile.get("workPreference") or "").strip()
    projects = profile.get("projects") or []

    if qid in ("background.summary", "background.elevator_pitch_90s") and title:
        parts = [title]
        if yoe:
            parts.append(f"with {yoe} years of experience")
        if company:
            parts.append(f"currently at {company}")
        sentence = " ".join(parts) + "."
        if skills:
            sentence += f" Core tools and areas: {', '.join(skills)}."
        if city or country:
            loc = ", ".join(p for p in (city, country) if p)
            sentence += f" Based in {loc}."
        return sentence, "profile.{currentTitle,yearsOfExperience,currentCompany,skills,city,country}"

    if qid == "background.primary_role_family" and title:
        return title, "profile.currentTitle"

    if qid == "work_auth.describe_work_auth" and country:
        req_spons = profile.get("requiresSponsorship")
        if req_spons is True:
            return (
                f"Authorized to work in {country}; requires employment visa sponsorship for roles based outside {country}.",
                "profile.{country,requiresSponsorship}",
            )
        if req_spons is False:
            return f"Authorized to work in {country}.", "profile.{country,requiresSponsorship}"

    if qid == "motivation.why_remote_role" and work_pref and "remote" in work_pref.lower():
        if title:
            return (
                f"Focused on {title} roles suited to remote collaboration ({work_pref}).",
                "profile.{currentTitle,workPreference}",
            )

    if qid == "projects.portfolio_highlight" and isinstance(projects, list) and projects:
        p0 = projects[0]
        if isinstance(p0, dict) and p0.get("name"):
            return f"{p0['name']} — {p0.get('description', '')}".strip(" —"), "profile.projects[0]"

    return None, ""


def _classify_dependency(q: dict[str, Any], status: str) -> str | None:
    if status in USABLE_TARGET_CLASSIFICATIONS:
        return None
    cat = str(q.get("category") or "")
    qid = str(q.get("question_id") or "")
    if status == "CONTEXTUAL_TEMPLATE":
        return "MISSING_COMPANY_CONTEXT" if "company" in qid or "why_this" in qid else "MISSING_JOB_CONTEXT"
    if status == "OPTIONAL_UNANSWERED":
        return "OPTIONAL_SENSITIVE"
    if status == "PLACEHOLDER":
        return "MISSING_CANDIDATE_FACT"
    if cat == "compliance_declarations" or status == "REQUIRES_AUTHORIZATION":
        return "MISSING_AUTHORIZATION"
    if cat == "work_authorization_sponsorship":
        return "MISSING_COUNTRY_CONTEXT"
    if cat == "employment_history" and "date" in qid:
        return "MISSING_EMPLOYMENT_DATE"
    if cat == "technical_functional_expertise":
        return "MISSING_SKILL_EVIDENCE"
    if cat == "behavioral_situational":
        return "MISSING_PROFESSIONAL_STORY"
    return "MISSING_CANDIDATE_FACT"


def resolve_candidate_question(
    question_def: dict[str, Any],
    profile: dict[str, Any],
    answers_index: dict[str, tuple[str, str]],
    *,
    profile_version: str | None = None,
) -> dict[str, Any]:
    """Resolve one taxonomy definition strictly against one candidate's private data."""
    cid = str(profile.get("candidateId") or "").strip().upper()
    qid = str(question_def["question_id"])
    category = str(question_def.get("category") or "general")
    canonical = str(question_def.get("canonical_question") or "")
    alts = list(question_def.get("alternative_phrasings") or [])
    field_type = str(question_def.get("expected_field_type") or "text")
    sensitive = bool(question_def.get("sensitive", False))
    contextual = bool(question_def.get("contextual", False))
    req_fields = list(question_def.get("required_fields") or [])
    optional = bool(question_def.get("optional", False))

    answer: str | None = None
    status = "REQUIRES_CANDIDATE"
    source: list[str] = []
    source_type: str | None = None
    allowed_for_autofill = False
    requires_review = True

    def _accept_bank_hit(raw_key: str, raw_val: str, src_type: str, autofill_ok: bool) -> None:
        nonlocal answer, status, source, source_type, allowed_for_autofill, requires_review
        if _is_placeholder(raw_val):
            answer = str(raw_val)
            status = "PLACEHOLDER"
            source = [f"answers.json:{raw_key}"]
            source_type = src_type
        else:
            answer = str(raw_val).strip()
            status = "APPROVED_ANSWER"
            source = [f"answers.json:{raw_key}"]
            source_type = src_type
            allowed_for_autofill = autofill_ok and not contextual
            requires_review = not allowed_for_autofill

    # Level 1: exact / normalized match in candidate's own answers.json
    for phr in (canonical, *alts):
        norm = normalize_question(phr)
        if norm and norm in answers_index:
            rk, rv = answers_index[norm]
            _accept_bank_hit(rk, rv, "answers_bank", not sensitive)
            break

    # Level 2: explicit discriminating-token alias rules (safe for sensitive fields)
    if answer is None and answers_index and qid in _SAFE_ALIAS_RULES:
        for pat in _SAFE_ALIAS_RULES[qid]:
            for nk, (rk, rv) in answers_index.items():
                if pat.search(nk):
                    _accept_bank_hit(rk, rv, "answers_bank_alias", not sensitive)
                    break
            if answer is not None:
                break

    # Level 3: high-confidence fuzzy match against canonical + alt phrasings (non-sensitive only)
    if answer is None and not sensitive and answers_index:
        norm_targets = [normalize_question(p) for p in (canonical, *alts) if normalize_question(p)]
        best_ratio = 0.0
        best_pair: tuple[str, str] | None = None
        for nt in norm_targets:
            for nk, pair in answers_index.items():
                if not nk:
                    continue
                r = difflib.SequenceMatcher(None, nt, nk).ratio()
                if r > best_ratio:
                    best_ratio = r
                    best_pair = pair
        if best_pair is not None and best_ratio >= 0.80:
            rk, rv = best_pair
            _accept_bank_hit(rk, rv, "answers_bank_fuzzy", best_ratio >= 0.88)

    # Level 4: canonical profile fact
    if answer is None and req_fields:
        values = {f: _extract_profile_fact(profile, f) for f in req_fields}
        if all(v is not None for v in values.values()):
            if len(req_fields) == 1:
                raw_v = values[req_fields[0]]
                if isinstance(raw_v, (str, int, float, bool)):
                    answer = str(raw_v)
                elif isinstance(raw_v, list):
                    answer = ", ".join(str(x) for x in raw_v[:15] if isinstance(x, (str, int, float)))
                if answer and not _is_placeholder(answer):
                    status = "VERIFIED_FACT"
                    source = [f"profile.json:{req_fields[0]}"]
                    source_type = "profile"
                    allowed_for_autofill = not sensitive
                    requires_review = sensitive

    # Level 5: deterministic derivation
    if answer is None:
        derived_val, derived_src = _build_derived_fact(question_def, profile)
        if derived_val and not _is_placeholder(derived_val):
            answer = derived_val
            status = "DERIVED_FACT"
            source = [derived_src]
            source_type = "derived"
            allowed_for_autofill = not sensitive
            requires_review = sensitive

    # Level 6: grounded descriptive generation (never fabricates stories/metrics)
    if answer is None:
        gen_val, gen_src = _build_grounded_generated(question_def, profile)
        if gen_val and not _is_placeholder(gen_val):
            answer = gen_val
            status = "GROUNDED_GENERATED"
            source = [gen_src]
            source_type = "grounded_generated"
            allowed_for_autofill = False
            requires_review = True

    # Level 7: unresolved with explicit dependency classification
    if answer is None:
        if contextual:
            status = "CONTEXTUAL_TEMPLATE"
            requires_review = True
        elif sensitive and optional:
            status = "OPTIONAL_UNANSWERED"
            requires_review = False
        elif category in ("compliance_declarations", "authorization"):
            status = "REQUIRES_AUTHORIZATION" if sensitive else "REQUIRES_CANDIDATE"
        else:
            status = "REQUIRES_CANDIDATE"

    return {
        "question_id": qid,
        "candidate_id": cid,
        "category": category,
        "canonical_question": canonical,
        "alternative_phrasings": alts,
        "expected_field_type": field_type,
        "answer": answer,
        "answer_status": status,
        "dependency_type": _classify_dependency(question_def, status),
        "answer_source": source,
        "source_type": source_type,
        "verification_status": "verified" if status in USABLE_TARGET_CLASSIFICATIONS else "unverified",
        "country_context": profile.get("country") or None,
        "role_context": question_def.get("role_context"),
        "candidate_approved": status == "APPROVED_ANSWER",
        "allowed_for_autofill": allowed_for_autofill,
        "requires_review": requires_review,
        "sensitive": sensitive,
        "profile_version": profile_version,
    }


def lookup_via_taxonomy(question: str, profile: dict[str, Any]) -> str | None:
    """Resolve a missing answer strictly from the candidate's own profile via the shared taxonomy.

    Returns ``None`` for sensitive, contextual, or unverified questions. Zero global candidate state.
    """
    if not profile:
        return None
    norm_q = normalize_question(question)
    if not norm_q:
        return None
    q_def = _taxonomy_phrase_index().get(norm_q)
    if q_def is None:
        return None
    rec = resolve_candidate_question(q_def, profile, {})
    if rec["allowed_for_autofill"] and rec["answer_status"] in {"VERIFIED_FACT", "DERIVED_FACT"}:
        return rec["answer"]
    return None


def build_candidate_catalog(
    profile: dict[str, Any],
    answers: dict[str, Any],
    taxonomy: dict[str, Any] | None = None,
    *,
    profile_version: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a candidate-isolated question catalog and honest quality/dependency summary."""
    tax = taxonomy or load_shared_taxonomy()
    answers_index: dict[str, tuple[str, str]] = {}
    for k, v in (answers or {}).items():
        nk = normalize_question(str(k))
        if nk and nk not in answers_index:
            answers_index[nk] = (str(k), "" if v is None else str(v))

    records = [
        resolve_candidate_question(q, profile, answers_index, profile_version=profile_version)
        for q in tax["questions"]
    ]
    by_status: dict[str, int] = {}
    by_dep: dict[str, int] = {}
    for rec in records:
        st = rec["answer_status"]
        by_status[st] = by_status.get(st, 0) + 1
        dep = rec.get("dependency_type")
        if dep:
            by_dep[dep] = by_dep.get(dep, 0) + 1

    usable = sum(by_status.get(s, 0) for s in USABLE_TARGET_CLASSIFICATIONS)
    total_q = len(records)
    summary = {
        "candidate_id": str(profile.get("candidateId") or "").strip().upper(),
        "total_question_records": total_q,
        "unique_canonical_questions": len({r["question_id"] for r in records}),
        "original_answer_count": len(answers or {}),
        "unique_normalized_answers": len(answers_index),
        "usable_supported_answers": usable,
        "counts_by_status": dict(sorted(by_status.items())),
        "unresolved_by_dependency": dict(sorted(by_dep.items())),
        "coverage_pct": round((usable / total_q) * 100, 1) if total_q else 0.0,
        "target_750_questions_met": total_q >= 750,
        "target_501_answers_met": usable >= 501,
    }
    return records, summary
