"""Candidate-isolated question taxonomy loader, quality classifier, and resolver.

Resolution hierarchy (strictly isolated per candidate, zero cross-candidate fallback):
  1. Exact verified candidate answer (`answers.json`)
  2. Canonical candidate fact (`profile.json`)
  3. Deterministic calculation (e.g. location composition, YoE formatting)
  4. Approved semantic/normalized question matching
  5. Grounded contextual template (derived solely from verified candidate facts)
  6. Unresolved (`REQUIRES_CANDIDATE` / `REQUIRES_AUTHORIZATION` / `OPTIONAL_UNANSWERED`)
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


def normalize_question(text: str) -> str:
    return _NORM_RE.sub(" ", (text or "").lower()).strip()


@lru_cache(maxsize=1)
def load_shared_taxonomy(path: Path | None = None) -> dict[str, Any]:
    target = path or TAXONOMY_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
        raise ValueError(f"Invalid shared question taxonomy at {target}")
    return data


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
    skills = profile.get("skills") or []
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

    def _flat_skills() -> list[str]:
        if isinstance(skills, dict):
            return [str(s) for vals in skills.values() if isinstance(vals, list) for s in vals if str(s).strip()]
        if isinstance(skills, list):
            return [str(s) for s in skills if isinstance(s, (str, int, float)) and str(s).strip()]
        return []

    flat_sk = _flat_skills()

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

    # Level 1: exact / normalized match in candidate's own answers.json
    candidates_to_check = [canonical, *alts]
    for phr in candidates_to_check:
        norm = normalize_question(phr)
        if norm and norm in answers_index:
            raw_key, raw_val = answers_index[norm]
            if _is_placeholder(raw_val):
                answer = str(raw_val)
                status = "PLACEHOLDER"
                source = [f"answers.json:{raw_key}"]
                source_type = "answers_bank"
            else:
                answer = str(raw_val).strip()
                status = "APPROVED_ANSWER"
                source = [f"answers.json:{raw_key}"]
                source_type = "answers_bank"
                allowed_for_autofill = not sensitive and not contextual
                requires_review = sensitive or contextual
            break

    # Level 1b: high-confidence fuzzy match (ratio >= 0.80) for non-sensitive answers
    if answer is None and not sensitive and answers_index:
        norm_c = normalize_question(canonical)
        best_ratio = 0.0
        best_pair: tuple[str, str] | None = None
        for nk, pair in answers_index.items():
            if not nk:
                continue
            r = difflib.SequenceMatcher(None, norm_c, nk).ratio()
            if r > best_ratio:
                best_ratio = r
                best_pair = pair
        if best_pair is not None and best_ratio >= 0.80:
            raw_key, raw_val = best_pair
            if _is_placeholder(raw_val):
                answer = str(raw_val)
                status = "PLACEHOLDER"
                source = [f"answers.json:{raw_key}"]
                source_type = "answers_bank_fuzzy"
            else:
                answer = str(raw_val).strip()
                status = "APPROVED_ANSWER"
                source = [f"answers.json:{raw_key}"]
                source_type = "answers_bank_fuzzy"
                allowed_for_autofill = not contextual and best_ratio >= 0.88
                requires_review = contextual or best_ratio < 0.88

    # Level 2: canonical profile fact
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

    # Level 3: deterministic derivation
    if answer is None:
        derived_val, derived_src = _build_derived_fact(question_def, profile)
        if derived_val and not _is_placeholder(derived_val):
            answer = derived_val
            status = "DERIVED_FACT"
            source = [derived_src]
            source_type = "derived"
            allowed_for_autofill = not sensitive
            requires_review = sensitive

    # Level 4/5: contextual templates or optional sensitive questions
    if answer is None:
        if contextual:
            status = "CONTEXTUAL_TEMPLATE"
            requires_review = True
        elif sensitive and optional:
            status = "OPTIONAL_UNANSWERED"
            requires_review = False
        elif category in ("compliance", "authorization"):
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


def build_candidate_catalog(
    profile: dict[str, Any],
    answers: dict[str, Any],
    taxonomy: dict[str, Any] | None = None,
    *,
    profile_version: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a candidate-isolated question catalog and honest quality summary."""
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
    for rec in records:
        st = rec["answer_status"]
        by_status[st] = by_status.get(st, 0) + 1

    usable = sum(by_status.get(s, 0) for s in USABLE_TARGET_CLASSIFICATIONS)
    total_q = len(records)
    summary = {
        "candidate_id": str(profile.get("candidateId") or "").strip().upper(),
        "total_question_records": total_q,
        "unique_canonical_questions": len({r["question_id"] for r in records}),
        "original_answer_count": len(answers or {}),
        "usable_supported_answers": usable,
        "counts_by_status": dict(sorted(by_status.items())),
        "coverage_pct": round((usable / total_q) * 100, 1) if total_q else 0.0,
        "target_750_questions_met": total_q >= 750,
        "target_501_answers_met": usable >= 501,
    }
    return records, summary
