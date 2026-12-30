"""Candidate-isolated question taxonomy loader, quality classifier, and resolver.

Resolution hierarchy (strictly isolated per candidate, zero cross-candidate fallback):
  1. Exact / normalized match in candidate's own `answers.json`
  2. Explicit token-guarded alias rules (safe for `sensitive=True` work-auth/comp/EEO)
  3. Entity-guarded high-confidence fuzzy match (non-sensitive, non-entity-critical only)
  4. Canonical candidate fact (`profile.json` + optional normalized sidecars)
  5. Deterministic derivation (location, headline, timeline, education, links, auth)
  6. Grounded descriptive / skill / story composition (`GROUNDED_GENERATED`, strictly
     from that candidate's verified evidence — zero fabrication of metrics, dates, or stories)
  7. Unresolved with explicit mutually exclusive status & `dependency_type`

Never allows a placeholder answer (e.g. "TBD") in `answers.json` to shadow a verified
profile/derived/grounded answer. Tracks `reconciliation_ok` in every quality summary.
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

# Categories where blind fuzzy matching is strictly forbidden because two questions
# can share >80% boilerplate tokens while asking for completely different entities/skills.
_NO_FUZZY_CATEGORIES = frozenset(
    {
        "identity_contact",
        "location_geography",
        "compensation_preferences",
        "work_authorization_sponsorship",
        "compliance_declarations",
        "technical_functional_expertise",
        "experience_seniority",
        "employment_history",
        "education_qualifications",
    }
)

# Discriminating tokens that must agree before accepting a fuzzy match.
_DISCRIMINATING_TOKENS = frozenset(
    {
        "city", "state", "province", "country", "postal", "zip", "pin", "street", "address",
        "timezone", "title", "role", "company", "employer", "name", "first", "last", "middle",
        "email", "phone", "mobile", "linkedin", "github", "portfolio", "website",
        "current", "previous", "expected", "desired", "minimum", "annual", "monthly", "hourly",
        "salary", "ctc", "notice", "start", "end", "graduation", "degree", "major", "minor",
        "gpa", "cgpa", "institution", "college", "university", "diploma", "bachelor", "master",
        "india", "us", "usa", "uk", "canada", "australia", "singapore", "uae", "dubai", "europe",
        "sql", "python", "java", "javascript", "typescript", "react", "nextjs", "nodejs", "fastapi",
        "aws", "azure", "gcp", "databricks", "pyspark", "adf", "snowflake", "dbt", "airflow",
        "kafka", "docker", "kubernetes", "terraform", "servicenow", "powershell", "bash", "linux",
        "windows", "macos", "cisco", "iam", "pam", "cyberark", "entra", "m365", "intune", "okta",
        "rag", "llm", "mcp", "langchain", "langgraph", "git", "devops", "cicd", "saml", "oauth",
    }
)

# Explicit discriminating-token rules mapping real historical ATS phrasings to canonical IDs.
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
    "employment.current_title": (
        re.compile(r"^(current\s+)?(job\s+)?title$"),
        re.compile(r"\bcurrent\s+or\s+(most\s+recent|last)\s+(job\s+)?title\b"),
    ),
    "employment.current_company": (
        re.compile(r"^(current\s+)?(company|employer)(\s+name)?$"),
        re.compile(r"\bcurrent\s+or\s+(most\s+recent|last)\s+(company|employer)\b"),
    ),
    "availability.earliest_start_date": (
        re.compile(r"\b(when can you start|earliest.*start|preferred start date|start date|availability to start|date can you join)\b"),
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

# Keyword matchers for grounded skill-evidence resolution (`tech.*`, `tools.*`, `experience.years_*`).
_SKILL_QUERY_TERMS: dict[str, tuple[str, ...]] = {
    "tech.ai_llms": ("llm", "openai", "claude", "gemini", "anthropic", "gpt", "large language model"),
    "tech.ai_agents": ("agent", "agents", "agentic", "multi-agent", "crewai", "autogen", "langgraph"),
    "tech.ai_rag": ("rag", "retrieval", "llamaindex", "embeddings", "vector"),
    "tech.ai_prompt_eng": ("prompt engineering", "prompt", "prompts"),
    "tech.ai_evals": ("ai eval", "evaluation", "evals", "hallucination"),
    "tech.ai_langchain_langgraph": ("langchain", "langgraph"),
    "tech.ai_mcp": ("mcp", "model context protocol"),
    "tech.ai_vector_db": ("pgvector", "pinecone", "faiss", "vector"),
    "tech.ai_fastapi": ("fastapi", "flask", "django"),
    "tech.ai_nextjs_react": ("react", "next.js", "nextjs"),
    "tech.ai_typescript": ("typescript",),
    "tech.ai_nodejs": ("node.js", "nodejs", "express"),
    "tech.de_azure": ("microsoft azure", "azure"),
    "tech.de_adf": ("azure data factory", "adf"),
    "tech.de_databricks": ("databricks",),
    "tech.de_pyspark": ("pyspark", "spark"),
    "tech.de_adls": ("adls", "data lake"),
    "tech.de_synapse": ("synapse",),
    "tech.de_fabric": ("microsoft fabric", "fabric"),
    "tech.de_etl": ("etl", "elt", "data pipeline", "ingestion"),
    "tech.de_sql_server": ("sql server", "t-sql", "tsql"),
    "tech.de_data_quality": ("data quality", "reconciliation", "schema validation", "data validation"),
    "tech.cloud_m365": ("microsoft 365", "m365", "office 365"),
    "tech.cloud_entra": ("entra id", "azure active directory", "azure ad"),
    "tech.cloud_aws": ("aws", "ec2", "s3", "lambda", "cloudwatch", "vpc", "route 53"),
    "tech.cloud_gworkspace": ("google workspace", "g workspace", "gmail admin"),
    "tech.cloud_exchange": ("exchange online", "mail flow"),
    "tech.cloud_intune": ("intune", "hexnode", "mdm"),
    "tech.cloud_teams_sharepoint": ("teams", "sharepoint", "onedrive"),
    "tech.sec_iam": ("iam", "identity & access", "identity and access", "access management"),
    "tech.sec_pam": ("pam", "privileged access", "entra pim"),
    "tech.sec_cyberark": ("cyberark",),
    "tech.sec_zero_trust": ("zero trust", "least privilege"),
    "tech.sec_conditional_access": ("conditional access", "mfa", "sso"),
    "tech.sec_iga": ("iga", "access certification", "joiner-mover-leaver", "access review"),
    "tech.sec_protocols": ("saml", "oauth", "openid", "scim"),
    "tech.sec_threat": ("vulnerability management", "security monitoring", "threat detection", "security auditing"),
    "tech.auto_servicenow": ("servicenow",),
    "tech.auto_workflow": ("workflow automation", "process automation", "infrastructure automation", "power automate"),
    "tech.auto_cisco": ("cisco", "network monitoring"),
    "tech.auto_infra_ops": ("it infrastructure", "incident management", "escalation", "troubleshooting"),
    "tools.git_version_control": ("git", "github", "gitlab", "azure devops"),
    "tools.linux_cli": ("linux", "unix"),
    "tools.windows_os": ("windows",),
    "tools.macos_os": ("macos", "mac os"),
    "tools.sql_general": ("sql", "t-sql", "postgresql", "mysql", "sql server"),
    "tools.python_general": ("python",),
    "tools.bash_shell": ("bash", "shell"),
    "tools.powershell_general": ("powershell",),
    "tools.rest_apis": ("rest api", "rest apis", "api integration", "apis", "webhooks"),
    "tools.json_yaml": ("json", "yaml", "parquet", "csv"),
    "tools.docker": ("docker", "container"),
    "tools.cicd": ("ci/cd", "github actions", "azure devops"),
    "tools.streamlit": ("streamlit",),
    "tools.n8n": ("n8n",),
}

# Stopwords excluded when deriving keyword overlap between canonical questions and evidence.
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "have", "your", "you", "about",
        "how", "what", "when", "where", "which", "who", "why", "describe", "tell", "walk",
        "through", "give", "example", "time", "experience", "hands", "using", "used", "work",
        "worked", "working", "role", "most", "more", "are", "was", "were", "been", "being",
        "can", "could", "would", "should", "will", "into", "over", "under", "between", "such",
        "like", "any", "all", "our", "their", "them", "they", "has", "had", "did", "does",
        "not", "yes", "also", "very", "comfortable", "level", "proficient", "proficiency",
        "years", "many", "building", "built", "managing", "managed", "writing", "designing",
        "implementing", "project", "projects", "production", "general", "core", "best",
    }
)


def normalize_question(text: str) -> str:
    return _NORM_RE.sub(" ", (text or "").lower()).strip()


def _content_tokens(text: str) -> set[str]:
    return {t for t in normalize_question(text).split() if len(t) >= 3 and t not in _STOPWORDS}


def _discriminating_tokens(text: str) -> set[str]:
    return {t for t in normalize_question(text).split() if t in _DISCRIMINATING_TOKENS}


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
    if len(s) <= 60 and ("to be confirmed" in s or "pending candidate" in s or "placeholder" in s):
        return True
    return False


def _read_json_if_exists(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _normalize_skills(profile: dict[str, Any], sidecars: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize skills across all 4 observed candidate schemas + skills-matrix.json."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(skill: str, group: str, source: str, verified: bool, years: Any = None, context: str = "") -> None:
        s = str(skill).strip()
        if not s:
            return
        key = s.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(
            {
                "skill": s,
                "group": group,
                "evidence_source": source,
                "verified": verified,
                "years": years,
                "context": context,
            }
        )

    matrix = sidecars.get("skills_matrix")
    if isinstance(matrix, dict) and isinstance(matrix.get("skills"), list):
        for entry in matrix["skills"]:
            if isinstance(entry, dict) and entry.get("skill"):
                _add(
                    str(entry["skill"]),
                    str(entry.get("group") or "general"),
                    str(entry.get("evidence_source") or "knowledge/skills-matrix.json"),
                    bool(entry.get("verified", False)),
                    entry.get("years"),
                    str(entry.get("context") or ""),
                )

    sk_side = sidecars.get("skills")
    if isinstance(sk_side, dict):
        groups = sk_side.get("groups")
        if isinstance(groups, dict):
            for grp, items in groups.items():
                if isinstance(items, list):
                    for it in items:
                        _add(str(it), str(grp), "skills.json", True)
        for it in sk_side.get("flat") or []:
            _add(str(it), "general", "skills.json", True)

    for field, src_label, default_verified in (
        ("skills", "profile.skills", True),
        ("skillGroups", "profile.skillGroups", True),
        ("skillsFromTeamPortfolio", "profile.skillsFromTeamPortfolio", False),
    ):
        raw = profile.get(field)
        if isinstance(raw, dict):
            for grp, items in raw.items():
                if isinstance(items, list):
                    for it in items:
                        _add(str(it), str(grp), src_label, default_verified)
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    grp = str(item.get("group") or "general")
                    for sub in item.get("items") or []:
                        _add(str(sub), grp, src_label, default_verified)
                elif isinstance(item, (str, int, float)):
                    _add(str(item), "general", src_label, default_verified)
    return out


def load_candidate_knowledge_bundle(
    candidate_dir: Path | None,
    profile: dict[str, Any],
    *,
    candidate_id: str | None = None,
) -> dict[str, Any]:
    """Load and normalize optional candidate-local sidecars strictly from one candidate dir."""
    sidecars: dict[str, Any] = {}
    if candidate_dir is not None and candidate_dir.is_dir():
        sidecars["skills"] = _read_json_if_exists(candidate_dir / "skills.json")
        sidecars["experience"] = _read_json_if_exists(candidate_dir / "experience.json")
        sidecars["projects"] = _read_json_if_exists(candidate_dir / "projects.json")
        sidecars["education"] = _read_json_if_exists(candidate_dir / "education.json")
        sidecars["skills_matrix"] = _read_json_if_exists(candidate_dir / "knowledge" / "skills-matrix.json")
        sidecars["stories"] = _read_json_if_exists(candidate_dir / "knowledge" / "professional-stories.json")

    cid = str(candidate_id or profile.get("candidateId") or "").strip().upper()
    skills = _normalize_skills(profile, sidecars)

    exp_roles: list[dict[str, Any]] = []
    exp_side = sidecars.get("experience")
    if isinstance(exp_side, dict) and isinstance(exp_side.get("roles"), list):
        exp_roles = [r for r in exp_side["roles"] if isinstance(r, dict)]
    elif isinstance(profile.get("experience"), list):
        exp_roles = [r for r in profile["experience"] if isinstance(r, dict)]

    achievements: list[dict[str, Any]] = []
    if isinstance(exp_side, dict) and isinstance(exp_side.get("achievements"), list):
        achievements = [a for a in exp_side["achievements"] if isinstance(a, dict)]
    elif isinstance(profile.get("achievements"), list):
        achievements = [a for a in profile["achievements"] if isinstance(a, dict)]

    edu_list: list[dict[str, Any]] = []
    edu_side = sidecars.get("education")
    if isinstance(edu_side, dict) and isinstance(edu_side.get("education"), list):
        edu_list = [e for e in edu_side["education"] if isinstance(e, dict)]
    elif isinstance(profile.get("education"), list):
        edu_list = [e for e in profile["education"] if isinstance(e, dict)]

    projects: list[dict[str, Any]] = []
    proj_side = sidecars.get("projects")
    raw_projects = (
        proj_side.get("projects")
        if isinstance(proj_side, dict) and isinstance(proj_side.get("projects"), list)
        else profile.get("projects")
    )
    if isinstance(raw_projects, list):
        for p in raw_projects:
            if isinstance(p, dict):
                projects.append(p)
            elif isinstance(p, str) and p.strip():
                projects.append({"name": p.strip(), "description": p.strip()})

    stories_data = sidecars.get("stories")
    stories: list[dict[str, Any]] = []
    if isinstance(stories_data, dict) and isinstance(stories_data.get("stories"), list):
        stories = [s for s in stories_data["stories"] if isinstance(s, dict)]

    return {
        "candidate_id": cid,
        "skills": skills,
        "skill_text_blob": " | ".join(
            f"{s['skill']} ({s['group']}) {s.get('context', '')}" for s in skills
        ).lower(),
        "experience_roles": exp_roles,
        "achievements": achievements,
        "education": edu_list,
        "projects": projects,
        "contributions": [
            str(c).strip()
            for c in (profile.get("contributionsFromTeamPortfolio") or [])
            if str(c).strip()
        ],
        "stories": stories,
    }


def _extract_profile_fact(profile: dict[str, Any], field: str) -> Any:
    if not field:
        return None
    if field in profile and profile[field] not in (None, "", []):
        return profile[field]
    return None


def _flat_skills(profile: dict[str, Any], bundle: dict[str, Any] | None = None) -> list[str]:
    if bundle is not None and bundle.get("skills"):
        return [str(s["skill"]) for s in bundle["skills"] if s.get("skill")]
    return [s["skill"] for s in _normalize_skills(profile, {})]


def _match_skill_evidence(
    q: dict[str, Any],
    bundle: dict[str, Any],
) -> tuple[str | None, str, bool]:
    """Match a `tech.*` / `tools.*` question strictly against the candidate's own evidence."""
    qid = str(q.get("question_id") or "")
    cat = str(q.get("category") or "")
    if cat not in ("technical_functional_expertise", "general_tools_skills"):
        return None, "", False

    skills = bundle.get("skills") or []
    if not skills:
        return None, "", False

    canonical = str(q.get("canonical_question") or "")
    terms = _SKILL_QUERY_TERMS.get(qid)
    if not terms:
        # Derive conservative terms directly from the question_id suffix and content tokens.
        suffix = qid.split(".", 1)[-1].replace("_", " ").lower()
        toks = [t for t in _content_tokens(canonical) if len(t) >= 4]
        terms = tuple(dict.fromkeys([*([suffix] if len(suffix) >= 4 else []), *toks]))

    matched_entries: list[dict[str, Any]] = []
    for entry in skills:
        s_low = str(entry.get("skill") or "").lower()
        g_low = str(entry.get("group") or "").lower()
        c_low = str(entry.get("context") or "").lower()
        hay = f"{s_low} {g_low} {c_low}"
        for t in terms:
            tl = t.lower()
            if len(tl) <= 3:
                if re.search(rf"\b{re.escape(tl)}\b", hay):
                    matched_entries.append(entry)
                    break
            elif tl in hay:
                matched_entries.append(entry)
                break

    if not matched_entries:
        return None, "", False

    # Deduplicate skill labels while keeping exact provenance and honesty about verification.
    labels = list(dict.fromkeys(str(m["skill"]) for m in matched_entries))[:6]
    sources = list(dict.fromkeys(str(m.get("evidence_source") or "skills-matrix.json") for m in matched_entries))
    all_verified = all(bool(m.get("verified", False)) for m in matched_entries)
    exp_snippets: list[str] = []
    for role in bundle.get("experience_roles") or []:
        if not isinstance(role, dict):
            continue
        resps = role.get("responsibilities") or []
        if isinstance(resps, str):
            resps = [resps]
        for r in resps:
            rl = str(r).lower()
            if any(lbl.lower() in rl for lbl in labels):
                title = str(role.get("title") or "").strip()
                comp = str(role.get("company") or "").strip()
                prefix = f"{title} at {comp}: " if title and comp else ""
                exp_snippets.append(f"{prefix}{str(r).strip()}")
                break
        if exp_snippets:
            break

    base = f"Documented experience with {', '.join(labels)}."
    if exp_snippets:
        base += f" Applied in role — {exp_snippets[0]}"
    elif matched_entries[0].get("context"):
        base += f" Context: {matched_entries[0]['context']}"
    if not all_verified:
        base += " (Source marked unverified — pending candidate confirmation.)"
    return base, sources[0], all_verified


def _match_story_evidence(
    q: dict[str, Any],
    bundle: dict[str, Any],
) -> tuple[str | None, str]:
    """Match a behavioral/project/teamwork question against the candidate's real story bank."""
    cat = str(q.get("category") or "")
    if cat not in {
        "behavioral_situational",
        "projects_achievements",
        "communication_teamwork",
        "problem_solving_decisions",
        "leadership_ownership",
        "customer_stakeholder",
        "remote_distributed",
        "learning_adaptability_growth",
    }:
        return None, ""

    stories = bundle.get("stories") or []
    if not stories:
        return None, ""

    q_tokens = _content_tokens(str(q.get("canonical_question") or "") + " " + str(q.get("question_id") or "").replace(".", " ").replace("_", " "))
    best_score = 0
    best_story: dict[str, Any] | None = None
    for st in stories:
        if not isinstance(st, dict):
            continue
        tags = {str(t).lower().replace("-", " ").replace("_", " ") for t in (st.get("tags") or [])}
        tag_tokens = set()
        for tg in tags:
            tag_tokens.update(_content_tokens(tg))
        tag_tokens.update(_content_tokens(str(st.get("title") or "")))
        tag_tokens.update(_content_tokens(str(st.get("action") or "")))
        overlap = len(q_tokens & tag_tokens)
        if overlap > best_score:
            best_score = overlap
            best_story = st

    if best_story is None or best_score < 2:
        return None, ""

    parts: list[str] = []
    if best_story.get("title"):
        parts.append(f"{best_story['title']}:")
    if best_story.get("situation"):
        parts.append(str(best_story["situation"]).strip())
    if best_story.get("action"):
        parts.append(str(best_story["action"]).strip())
    if best_story.get("result"):
        parts.append(str(best_story["result"]).strip())
    metrics = best_story.get("metrics") or []
    if metrics:
        parts.append(f"Reported outcome: {', '.join(str(m) for m in metrics[:3])}.")
    if not best_story.get("verified", False):
        parts.append("(Grounded from documented profile/project record; pending candidate confirmation.)")
    sid = str(best_story.get("story_id") or "story")
    return " ".join(p for p in parts if p), f"knowledge/professional-stories.json:{sid}"


def _build_derived_fact(
    q: dict[str, Any],
    profile: dict[str, Any],
    bundle: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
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
    edu = (bundle or {}).get("education") or profile.get("education") or []
    exp = (bundle or {}).get("experience_roles") or profile.get("experience") or []
    projects = (bundle or {}).get("projects") or profile.get("projects") or []
    tz = str(profile.get("timezone") or "").strip()
    work_pref = str(profile.get("workPreference") or "").strip()
    req_spons = profile.get("requiresSponsorship")
    curr_sal = profile.get("currentSalary")
    exp_sal = profile.get("expectedSalary")
    sal_curr = str(profile.get("salaryCurrency") or "").strip()
    linkedin = str(profile.get("linkedin") or "").strip()
    github = str(profile.get("github") or "").strip()
    portfolio = str(profile.get("portfolio") or profile.get("website") or "").strip()
    flat_sk = _flat_skills(profile, bundle)

    # Guard country-specific work authorization against authorizedCountries / workAuthorization dicts.
    auth_countries = [str(c).strip().lower() for c in (profile.get("authorizedCountries") or []) if str(c).strip()]
    wa_raw = profile.get("workAuthorization")
    wa_dict = wa_raw if isinstance(wa_raw, dict) else {}
    india_auth: str | None = None
    us_auth: str | None = None
    if "india" in auth_countries or wa_dict.get("India") is True:
        india_auth = "Yes"
    elif country.lower() == "india" and not wa_dict:
        india_auth = "Yes"
    elif auth_countries and "india" not in auth_countries:
        india_auth = "No"
    if "united states" in auth_countries or "usa" in auth_countries or wa_dict.get("United States") is True:
        us_auth = "Yes"
    elif auth_countries and not any(c in auth_countries for c in ("united states", "usa", "us")):
        us_auth = "No"
    elif country and country.lower() not in {"united states", "usa", "us"} and wa_dict.get("international"):
        us_auth = "No"

    # Extract timeline defaults from normalized experience roles if flat fields are absent.
    if not company and exp and isinstance(exp[0], dict):
        company = str(exp[0].get("company") or "").strip()
    if not title and exp and isinstance(exp[0], dict):
        title = str(exp[0].get("title") or "").strip()
    if not prev_company and len(exp) >= 2 and isinstance(exp[1], dict):
        prev_company = str(exp[1].get("company") or "").strip()
    if not prev_title and len(exp) >= 2 and isinstance(exp[1], dict):
        prev_title = str(exp[1].get("title") or "").strip()

    simple_map: dict[str, tuple[str | None, str]] = {
        "identity.full_name": (full_name or None, "profile.fullName"),
        "identity.first_name": (first or None, "profile.firstName"),
        "identity.last_name": (last or None, "profile.lastName"),
        "location.city": (city or None, "profile.city"),
        "location.state": (state or None, "profile.state"),
        "location.country": (country or None, "profile.country"),
        "location.full_location": (
            ", ".join(p for p in (city, state, country) if p) if city else None,
            "profile.{city,state,country}",
        ),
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
        "work_auth.india": (india_auth, "profile.{authorizedCountries,workAuthorization,country}"),
        "work_auth.us": (us_auth, "profile.{authorizedCountries,workAuthorization,country}"),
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

    # Per-technology experience years ONLY if explicitly recorded in skills-matrix.json.
    if qid.startswith("experience.years_") and bundle is not None:
        tech_key = qid.replace("experience.years_", "").replace("_", " ")
        for sk in bundle.get("skills") or []:
            if sk.get("years") is not None and tech_key in str(sk.get("skill") or "").lower():
                return str(sk["years"]), str(sk.get("evidence_source") or "knowledge/skills-matrix.json")

    if qid == "employment.current_start_date" and exp and isinstance(exp[0], dict):
        sd = exp[0].get("startDate") or exp[0].get("start") or exp[0].get("dates")
        if sd:
            return str(sd), "experience[0].start"
    if qid == "employment.current_responsibilities" and exp and isinstance(exp[0], dict):
        resps = exp[0].get("responsibilities")
        if isinstance(resps, list) and resps:
            return "; ".join(str(r).strip() for r in resps[:5] if str(r).strip()), "experience[0].responsibilities"
        if isinstance(resps, str) and resps.strip():
            return resps.strip(), "experience[0].responsibilities"
    if qid == "education.institution_name":
        inst = str(profile.get("college") or "").strip()
        if not inst and edu and isinstance(edu[0], dict):
            inst = str(edu[0].get("institution") or edu[0].get("school") or "").strip()
        if inst:
            return inst, "education[0].institution"
    if qid == "education.major_field":
        fld = str(profile.get("major") or "").strip()
        if not fld and edu and isinstance(edu[0], dict):
            fld = str(edu[0].get("field") or edu[0].get("major") or "").strip()
        if fld:
            return fld, "education[0].field"
    if qid == "education.gpa" and profile.get("cgpa") not in (None, ""):
        return str(profile["cgpa"]), "profile.cgpa"
    if qid == "education.secondary_credential" and len(edu) >= 2 and isinstance(edu[1], dict):
        d2 = str(edu[1].get("degree") or "").strip()
        i2 = str(edu[1].get("institution") or "").strip()
        if d2:
            return f"{d2} — {i2}".strip(" —"), "education[1]"
    if qid == "certs.active_certifications":
        certs = profile.get("certifications")
        if isinstance(certs, list) and certs:
            return ", ".join(str(c).strip() for c in certs if str(c).strip()), "profile.certifications"
    if qid == "projects.flagship_project" and projects:
        p0 = projects[0]
        nm = p0.get("name") or p0.get("title") or ""
        desc = p0.get("description") or p0.get("summary") or ""
        if nm:
            return f"{nm}: {desc}".strip(": "), "projects[0]"
    if qid == "projects.second_project" and len(projects) >= 2:
        p1 = projects[1]
        nm = p1.get("name") or p1.get("title") or ""
        desc = p1.get("description") or p1.get("summary") or ""
        if nm:
            return f"{nm}: {desc}".strip(": "), "projects[1]"
    if qid == "projects.third_project" and len(projects) >= 3:
        p2 = projects[2]
        nm = p2.get("name") or p2.get("title") or ""
        desc = p2.get("description") or p2.get("summary") or ""
        if nm:
            return f"{nm}: {desc}".strip(": "), "projects[2]"
    return None, ""


def _build_grounded_generated(
    q: dict[str, Any],
    profile: dict[str, Any],
    bundle: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    """Compose strictly fact-grounded descriptive answers without inventing stories or metrics."""
    qid = str(q.get("question_id") or "")
    title = str(profile.get("currentTitle") or profile.get("headline") or "").strip()
    company = str(profile.get("currentCompany") or "").strip()
    yoe = str(profile.get("yearsOfExperience") or "").strip()
    country = str(profile.get("country") or "").strip()
    city = str(profile.get("city") or "").strip()
    skills = _flat_skills(profile, bundle)[:8]
    work_pref = str(profile.get("workPreference") or "").strip()
    projects = (bundle or {}).get("projects") or profile.get("projects") or []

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

    if qid == "projects.portfolio_highlight" and projects:
        p0 = projects[0]
        if isinstance(p0, dict) and p0.get("name"):
            return f"{p0['name']} — {p0.get('description', '')}".strip(" —"), "projects[0]"

    if bundle is not None:
        sk_ans, sk_src, _ = _match_skill_evidence(q, bundle)
        if sk_ans:
            return sk_ans, sk_src
        st_ans, st_src = _match_story_evidence(q, bundle)
        if st_ans:
            return st_ans, st_src

    return None, ""


def _fuzzy_match_safe(
    canonical: str,
    alts: list[str],
    category: str,
    sensitive: bool,
    answers_index: dict[str, tuple[str, str]],
) -> tuple[str, str] | None:
    """High-confidence fuzzy match with strict category & discriminating-token guards."""
    if sensitive or not answers_index or category in _NO_FUZZY_CATEGORIES:
        return None
    norm_targets = [normalize_question(p) for p in (canonical, *alts) if normalize_question(p)]
    best_ratio = 0.0
    best_pair: tuple[str, str] | None = None
    for nt in norm_targets:
        nt_disc = _discriminating_tokens(nt)
        for nk, pair in answers_index.items():
            if not nk:
                continue
            nk_disc = _discriminating_tokens(nk)
            if nt_disc != nk_disc:
                continue
            r = difflib.SequenceMatcher(None, nt, nk).ratio()
            if r > best_ratio:
                best_ratio = r
                best_pair = pair
    if best_pair is not None and best_ratio >= 0.86:
        return best_pair
    return None


def _classify_dependency(q: dict[str, Any], status: str) -> str | None:
    if status in USABLE_TARGET_CLASSIFICATIONS:
        return None
    cat = str(q.get("category") or "")
    qid = str(q.get("question_id") or "")
    if status == "CONTEXTUAL_TEMPLATE":
        return "MISSING_COMPANY_CONTEXT" if "company" in qid or "why_this" in qid else "MISSING_JOB_CONTEXT"
    if status == "OPTIONAL_UNANSWERED":
        return "OPTIONAL_SENSITIVE" if q.get("sensitive") else "OPTIONAL_NON_SENSITIVE"
    if status == "CONFLICTING":
        return "CONFLICTING_EVIDENCE"
    if status == "REQUIRES_AUTHORIZATION" or cat == "compliance_declarations":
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
    bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve one taxonomy definition strictly against one candidate's private data."""
    cid = str((bundle or {}).get("candidate_id") or profile.get("candidateId") or "").strip().upper()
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
    placeholder_fallback: tuple[str, str, str] | None = None
    status = "REQUIRES_CANDIDATE"
    source: list[str] = []
    source_type: str | None = None
    match_type = "none"
    allowed_for_autofill = False
    requires_review = True

    def _accept_bank_hit(raw_key: str, raw_val: str, src_type: str, m_type: str, autofill_ok: bool) -> None:
        nonlocal answer, placeholder_fallback, status, source, source_type, match_type, allowed_for_autofill, requires_review
        if _is_placeholder(raw_val):
            if placeholder_fallback is None:
                placeholder_fallback = (raw_key, str(raw_val), src_type)
            return
        answer = str(raw_val).strip()
        status = "APPROVED_ANSWER"
        source = [f"answers.json:{raw_key}"]
        source_type = src_type
        match_type = m_type
        allowed_for_autofill = autofill_ok and not contextual
        requires_review = not allowed_for_autofill

    # Level 1: exact / normalized match in candidate's own answers.json
    for phr in (canonical, *alts):
        norm = normalize_question(phr)
        if norm and norm in answers_index:
            rk, rv = answers_index[norm]
            _accept_bank_hit(rk, rv, "answers_bank", "exact", not sensitive)
            if answer is not None:
                break

    # Level 2: explicit discriminating-token alias rules (safe for sensitive fields)
    if answer is None and answers_index and qid in _SAFE_ALIAS_RULES:
        for pat in _SAFE_ALIAS_RULES[qid]:
            for nk, (rk, rv) in answers_index.items():
                if pat.search(nk):
                    _accept_bank_hit(rk, rv, "answers_bank_alias", "alias", not sensitive)
                    if answer is not None:
                        break
            if answer is not None:
                break

    # Level 3: guarded fuzzy match (strictly excluded for entity-critical/sensitive categories)
    if answer is None:
        fhit = _fuzzy_match_safe(canonical, alts, category, sensitive, answers_index)
        if fhit is not None:
            rk, rv = fhit
            _accept_bank_hit(rk, rv, "answers_bank_fuzzy", "fuzzy", False)

    # Level 4: canonical profile fact (also detects conflict with bank answer on deterministic facts)
    profile_val: str | None = None
    profile_src = ""
    if req_fields:
        values = {f: _extract_profile_fact(profile, f) for f in req_fields}
        if all(v is not None for v in values.values()) and len(req_fields) == 1:
            raw_v = values[req_fields[0]]
            if isinstance(raw_v, (str, int, float, bool)):
                profile_val = str(raw_v).strip()
            elif isinstance(raw_v, list):
                profile_val = ", ".join(str(x) for x in raw_v[:15] if isinstance(x, (str, int, float)))
            profile_src = f"profile.json:{req_fields[0]}"

    if answer is not None and profile_val and qid in {"location.country", "identity.full_name", "employment.current_company"}:
        if normalize_question(answer) != normalize_question(profile_val):
            status = "CONFLICTING"
            source.append(profile_src)
            allowed_for_autofill = False
            requires_review = True

    if answer is None and profile_val and not _is_placeholder(profile_val):
        answer = profile_val
        status = "VERIFIED_FACT"
        source = [profile_src]
        source_type = "profile"
        match_type = "profile"
        allowed_for_autofill = not sensitive
        requires_review = sensitive

    # Level 5: deterministic derivation
    if answer is None:
        derived_val, derived_src = _build_derived_fact(question_def, profile, bundle)
        if derived_val and not _is_placeholder(derived_val):
            answer = derived_val
            status = "DERIVED_FACT"
            source = [derived_src]
            source_type = "derived"
            match_type = "derived"
            allowed_for_autofill = not sensitive
            requires_review = sensitive

    # Level 6: grounded descriptive / skill-matrix / story-bank generation
    if answer is None:
        gen_val, gen_src = _build_grounded_generated(question_def, profile, bundle)
        if gen_val and not _is_placeholder(gen_val):
            answer = gen_val
            status = "GROUNDED_GENERATED"
            source = [gen_src]
            source_type = "grounded_generated"
            match_type = "grounded"
            allowed_for_autofill = False
            requires_review = True

    # Level 7: unresolved (preserve placeholder only if nothing real resolved)
    if answer is None:
        if placeholder_fallback is not None:
            rk, rv, src_type = placeholder_fallback
            answer = rv
            status = "PLACEHOLDER"
            source = [f"answers.json:{rk}"]
            source_type = src_type
            match_type = "placeholder"
            requires_review = True
        elif contextual:
            status = "CONTEXTUAL_TEMPLATE"
            requires_review = True
        elif optional:
            status = "OPTIONAL_UNANSWERED"
            requires_review = False
        elif category in ("compliance_declarations", "authorization"):
            status = "REQUIRES_AUTHORIZATION" if sensitive else "REQUIRES_CANDIDATE"
        else:
            status = "REQUIRES_CANDIDATE"

    # Honest provenance separation: exact string matching establishes match confidence,
    # NOT automatic candidate approval or factual verification.
    if status == "APPROVED_ANSWER":
        provenance_source = "UNVERIFIED_LEGACY"
        approval_status = "HISTORICAL_MATCH_UNCONFIRMED"
        match_conf = 1.0 if match_type == "exact" else (0.9 if match_type == "alias" else 0.86)
    elif status == "VERIFIED_FACT":
        provenance_source = "VERIFIED_DOCUMENT"
        approval_status = "PROFILE_FACT"
        match_conf = 1.0
    elif status == "DERIVED_FACT":
        provenance_source = "DETERMINISTIC_DERIVATION"
        approval_status = "DERIVED_FROM_PROFILE"
        match_conf = 1.0
    elif status == "GROUNDED_GENERATED":
        provenance_source = "GROUNDED_GENERATION"
        approval_status = "GROUNDED_DRAFT"
        match_conf = 0.85
    elif status == "CONFLICTING":
        provenance_source = "CONFLICTING_INFORMATION"
        approval_status = "CONFLICTING"
        match_conf = 0.0
    elif status == "PLACEHOLDER":
        provenance_source = "UNVERIFIED_LEGACY"
        approval_status = "PLACEHOLDER"
        match_conf = 1.0
    else:
        provenance_source = "NONE"
        approval_status = "PENDING_CANDIDATE"
        match_conf = 0.0

    if status == "CONFLICTING":
        autofill_perm = "BLOCKED_CONFLICT"
    elif sensitive and not allowed_for_autofill:
        autofill_perm = "BLOCKED_SENSITIVE"
    elif allowed_for_autofill:
        autofill_perm = "ALLOWED_AUTOFILL"
    elif answer is not None:
        autofill_perm = "REQUIRES_REVIEW"
    else:
        autofill_perm = "NONE"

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
        "provenance_source": provenance_source,
        "approval_status": approval_status,
        "match_type": match_type,
        "match_method": match_type,
        "match_confidence": match_conf,
        "autofill_permission": autofill_perm,
        "verification_status": "verified" if status in USABLE_TARGET_CLASSIFICATIONS else "unverified",
        "country_context": profile.get("country") or None,
        "role_context": question_def.get("role_context"),
        # Phase 7 fix: exact string match != candidate approval!
        "candidate_approved": False,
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
        tax_by_id = {q["question_id"]: q for q in load_shared_taxonomy()["questions"]}
        for qid, patterns in _SAFE_ALIAS_RULES.items():
            if qid == "location.full_location":
                continue  # answers.py owns the compact "City, Country" formatting
            if any(pat.search(norm_q) for pat in patterns):
                cand = tax_by_id.get(qid)
                if cand is not None and not cand.get("sensitive", False):
                    q_def = cand
                    break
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
    candidate_dir: Path | None = None,
    candidate_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a candidate-isolated question catalog and reconciled quality/dependency summary."""
    tax = taxonomy or load_shared_taxonomy()
    bundle = load_candidate_knowledge_bundle(candidate_dir, profile, candidate_id=candidate_id)
    answers_index: dict[str, tuple[str, str]] = {}
    for k, v in (answers or {}).items():
        nk = normalize_question(str(k))
        if nk and nk not in answers_index:
            answers_index[nk] = (str(k), "" if v is None else str(v))

    records = [
        resolve_candidate_question(
            q,
            profile,
            answers_index,
            profile_version=profile_version,
            bundle=bundle,
        )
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
    unresolved = total_q - usable
    reconciliation_ok = (
        sum(by_status.values()) == total_q
        and sum(by_dep.values()) == unresolved
    )
    summary = {
        "candidate_id": bundle["candidate_id"],
        "total_question_records": total_q,
        "unique_canonical_questions": len({r["question_id"] for r in records}),
        "original_answer_count": len(answers or {}),
        "unique_normalized_answers": len(answers_index),
        "usable_supported_answers": usable,
        "unresolved_total": unresolved,
        "counts_by_status": dict(sorted(by_status.items())),
        "unresolved_by_dependency": dict(sorted(by_dep.items())),
        "reconciliation_ok": reconciliation_ok,
        "coverage_pct": round((usable / total_q) * 100, 1) if total_q else 0.0,
        "target_750_questions_met": total_q >= 750,
        "target_501_answers_met": usable >= 501,
        "skills_indexed": len(bundle["skills"]),
        "stories_indexed": len(bundle["stories"]),
        "projects_indexed": len(bundle["projects"]),
        "experience_roles_indexed": len(bundle["experience_roles"]),
    }
    return records, summary
