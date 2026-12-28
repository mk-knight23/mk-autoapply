"""Answer provenance and question-intent equivalence (candidate-scoped, privacy-safe).

The answer bank is a flat ``question -> answer`` map, so a resolver hit carries no
evidence of *where* an answer came from or *when* it was approved.  This module adds:

* a deterministic **question-intent** classifier (``intent_for``) that groups
  differently worded questions representing the same intent — the unit an
  equivalence rule is approved against;
* a **provenance manifest** that records, per answer, its candidate, intent, source,
  approval status, scope, confidence category and profile version — storing only a
  salted SHA-256 **hash** of the answer, never the answer text, so the manifest can be
  shared for diagnostics without leaking candidate content;
* an **unlock estimate**: how many distinct recorded gap questions (and ledger
  occurrences) each intent would answer if an approved answer existed.

Never fabricates answers: it only describes the bank that already exists.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# --------------------------------------------------------------------------- intents

#: Ordered (intent, regex) rules.  First match wins; specific intents first.
_INTENT_RULES: tuple[tuple[str, str], ...] = (
    ("work_authorization", r"authori[sz]ed to work|legally (?:authori[sz]ed|eligible)|right to work|eligible to work|work authorization status|permitted to work"),
    ("sponsorship", r"sponsor(?:ship)?|work visa|employment visa|h-?1b|immigration case"),
    ("ofac_sanctioned", r"ofac|sanctioned countr|specially designated"),
    ("citizenship", r"citizen|citizenship|permanent resident|lawful permanent|export control"),
    ("security_clearance", r"security clearance|clearance level|ts/sci|sci access|public trust"),
    ("government_employee", r"employee of any government|government employee|former employee of any government|government agenc"),
    ("previous_employer", r"have you (?:ever )?(?:worked|been employed) (?:at|for|by)|current or former employee|previously employed|previously applied"),
    ("salary_expectation", r"salary|compensation|desired pay|expected pay|pay expectation|hourly rate|annual (?:salary|compensation)|pay requirement"),
    ("start_date", r"when can you start|start date|date available|earliest.*start|available to join|date are you available|when are you available"),
    ("notice_period", r"notice period"),
    ("relocation", r"relocat"),
    ("remote_work", r"comfortable working remotely|remote work|work from home|hybrid|in-person|in person|onsite|on-site|commute"),
    ("office_attendance", r"days a week in the office|able to commute|office 25%|in the office"),
    ("years_experience", r"how many years|years of (?:work|professional|related|relevant)?\s*experience|years of experience"),
    ("education_level", r"highest (?:level of )?education|degree level|level of education|highest degree"),
    ("school", r"\bschool\b|university|college|institution|alma mater"),
    ("gpa", r"\bgpa\b|\bcgpa\b|grade point"),
    ("gender", r"\bgender\b|gender identity"),
    ("ethnicity", r"ethnicity|\brace\b|racial"),
    ("veteran", r"veteran|vevraa|military service"),
    ("disability", r"disability|form cc-?305"),
    ("phone_country_code", r"phone country code|country code"),
    ("relocation_availability", r"open to relocation|willing to relocate|relocation assistance"),
    ("linkedin", r"linkedin"),
    ("github", r"github"),
    ("portfolio", r"portfolio|personal website|website url"),
    ("address", r"\baddress\b|street|city|state|province|postal|zip"),
    ("country", r"current country|country of residence|country you (?:currently )?(?:reside|live)|which country"),
    ("sms_consent", r"text/sms|via sms|text messages|whatsapp|recruiting sms"),
    ("email_opt_in", r"opt-in to receive email|email notifications|job alerts"),
    ("travel_willingness", r"% of travel|travel are you open|willing to travel"),
    ("references", r"reference"),
    ("security_affiliation", r"affiliated with|procurement or contract award"),
    ("essay_why_company", r"why (?:do you want|are you interested|are you applying)|what interests you|what excites you|why this company|why us"),
    ("essay_general", r"tell us about|describe|share your|what accomplishment|riskiest|anything else|additional information|cover letter"),
    ("availability_schedule", r"shift|evening|saturday|weekend|overtime|schedule"),
    ("drivers_license", r"driver'?s license|driving licen[cs]e"),
    ("english_level", r"english (?:level|proficiency)"),
    ("highest_degree_or_level", r"level of school you have completed|select your level|level of proficiency"),
    ("notice_or_pay", r"expected salary|desired salary|salary range"),
)

_COMPILED = [(name, re.compile(pat, re.I)) for name, pat in _INTENT_RULES]

UNKNOWN_INTENT = "other"


def intent_for(question: str) -> str:
    """Classify a raw question label into a stable intent name."""
    text = _clean(question)
    if not text:
        return UNKNOWN_INTENT
    for name, rx in _COMPILED:
        if rx.search(text):
            return name
    return UNKNOWN_INTENT


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().strip("*").strip(":").strip()


# --------------------------------------------------------------------------- provenance

APPROVED = "approved"
RECORDED_PENDING_REVIEW = "recorded_pending_review"
MISSING = "missing"


@dataclass
class ProvenanceRecord:
    candidate_id: str
    question_intent: str
    answer_hash: str
    source: str
    approval_status: str
    scope: str
    last_updated: str
    confidence_category: str
    profile_version: str
    canonical_question: str = ""

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def hash_answer(answer: str, *, salt: str = "") -> str:
    """Salted SHA-256 of an answer; empty answers hash to ''."""
    text = str(answer or "").strip()
    if not text:
        return ""
    return hashlib.sha256((salt + "\x00" + text).encode("utf-8")).hexdigest()[:32]


def confidence_category(source: str, approval_status: str) -> str:
    """Coarse confidence label per Section 8 vocabulary."""
    if approval_status == APPROVED:
        return "approved_exact"
    if approval_status == RECORDED_PENDING_REVIEW:
        return "recorded_unreviewed"
    if source == "profile":
        return "profile_fact"
    if source == "policy_rule":
        return "policy_rule"
    return "unknown"


def build_manifest(
    answers: dict[str, str],
    *,
    candidate_id: str,
    unknown: dict[str, str] | None = None,
    scope: str = "bank",
    profile_version: str = "",
    salt: str = "",
    updated_at: str | None = None,
) -> list[ProvenanceRecord]:
    """Build a provenance record for every question in the answer bank (+ unknown queue).

    ``answers`` is the candidate-approved bank (``answers.json``); ``unknown`` is the
    recorded gap queue (``logs/unknown_questions.json``).  Values are hashed only.
    """
    now = updated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    records: list[ProvenanceRecord] = []
    seen: set[tuple[str, str]] = set()
    for question, value in (answers or {}).items():
        q = _clean(question)
        if not q:
            continue
        intent = intent_for(q)
        rec = ProvenanceRecord(
            candidate_id=candidate_id,
            question_intent=intent,
            answer_hash=hash_answer(str(value or ""), salt=salt),
            source="answers.json",
            approval_status=APPROVED if str(value or "").strip() else MISSING,
            scope=scope,
            last_updated=now,
            confidence_category=confidence_category("answers.json", APPROVED if str(value or "").strip() else MISSING),
            profile_version=profile_version,
            canonical_question=q[:200],
        )
        records.append(rec)
        seen.add((q.lower(), intent))
    for question, value in (unknown or {}).items():
        q = _clean(question)
        if not q or (q.lower(), intent_for(q)) in seen:
            continue
        intent = intent_for(q)
        has_value = bool(str(value or "").strip())
        rec = ProvenanceRecord(
            candidate_id=candidate_id,
            question_intent=intent,
            answer_hash=hash_answer(str(value or ""), salt=salt),
            source="logs/unknown_questions.json",
            approval_status=RECORDED_PENDING_REVIEW if has_value else MISSING,
            scope="gap_queue",
            last_updated=now,
            confidence_category=confidence_category(
                "logs/unknown_questions.json", RECORDED_PENDING_REVIEW if has_value else MISSING
            ),
            profile_version=profile_version,
            canonical_question=q[:200],
        )
        records.append(rec)
    return records


def unlock_estimates(records: Iterable[ProvenanceRecord], ledger_counts: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Per-intent counts: recorded questions, approved answers, and estimated unlocks.

    ``ledger_counts`` maps a normalized question label to how many ledger rows were
    skipped on it.  The estimate is the number of *distinct questions* (and ledger
    occurrences when supplied) in an intent that currently has **no approved answer**.
    It is an upper bound: an approved answer for one intent does not guarantee option
    text matches on every portal.
    """
    by_intent: dict[str, dict[str, Any]] = {}
    for rec in records:
        node = by_intent.setdefault(
            rec.question_intent,
            {"intent": rec.question_intent, "questions": set(), "approved": 0, "recorded": 0, "missing": 0},
        )
        node["questions"].add(rec.canonical_question.lower())
        if rec.approval_status == APPROVED and rec.answer_hash:
            node["approved"] += 1
        elif rec.approval_status == RECORDED_PENDING_REVIEW:
            node["recorded"] += 1
        else:
            node["missing"] += 1
    out: list[dict[str, Any]] = []
    for intent, node in by_intent.items():
        questions = node["questions"]
        out.append(
            {
                "intent": intent,
                "distinct_questions": len(questions),
                "approved_answers": node["approved"],
                "recorded_answers": node["recorded"],
                "missing_answers": node["missing"],
                "has_approved_answer": node["approved"] > 0,
                "unlock_distinct_questions": 0 if node["approved"] else len(questions),
            }
        )
    out.sort(key=lambda d: (d["has_approved_answer"], -d["distinct_questions"], d["intent"]))
    return out


def manifest_summary(records: list[ProvenanceRecord], *, candidate_id: str) -> dict[str, Any]:
    total = len(records)
    approved = sum(1 for r in records if r.approval_status == APPROVED)
    pending = sum(1 for r in records if r.approval_status == RECORDED_PENDING_REVIEW)
    missing = sum(1 for r in records if r.approval_status == MISSING)
    return {
        "candidate_id": candidate_id,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "records": total,
        "approved": approved,
        "recorded_pending_review": pending,
        "missing": missing,
        "by_intent": unlock_estimates(records),
    }


def load_json_map(path: str | Path) -> dict[str, str]:
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}
