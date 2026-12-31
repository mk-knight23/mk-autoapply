"""Wellfound (formerly AngelList Talent) job search and live Persisted-GraphQL apply driver."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from playwright.sync_api import Page

from core.common.lifecycle import paused_before_submit
from core.common.answers import lookup, record_unknown
from core.common.company_guard import guard_reason as company_guard_reason
from core.common.cover_letters import generate as generate_cover_letter
from core.platforms.wellfound.graphql import GraphQLHTTPError, GraphQLQueryError, graphql
from core.common.logger import get_logger

logger = get_logger(__name__)

# Verified live Wellfound Apollo Persisted Query IDs
JOB_APPLICATION_MODAL_OP_ID = "tfe/b5d2e1bc45b331c5ec8e67c37dbae4a9af4cb71cb99c3a6b76c5aef9a3e3e3e5"
CREATE_JOB_APPLICATION_OP_ID = "tfe/e1130b525b8df982304eb2bc22f4a538ec6a8d4ba5cab1eb3908ba6317931d69"
ONGOING_APPLICATION_LIST_OP_ID = "tfe/7ccab2c69b73e366a6fe6ca6f33c0c3d1c011f7fe0e75cb0c40e48c98ac9c72b"

JOB_APPLICATION_MODAL_QUERY = """
query JobApplicationModal($jobListingId: ID!) {
  jobListing(id: $jobListingId) {
    id
    title
    offsiteListingUrl
    candidateNoteRequired
    currentUserApplied
    aiAssessmentRequired
    currentUserCompletedRequiredAiAssessment
    currentUserQualificationReport {
      errors
      warnings
    }
    startup {
      id
      name
    }
    questions {
      id
      kind
      question
      required
      options
    }
    applicationQuestionSets {
      id
    }
  }
}
""".strip()

CREATE_JOB_APPLICATION_MUTATION = """
mutation CreateJobApplication($input: CreateJobApplicationInput!) {
  jobListing: createJobApplication(input: $input) {
    id
    currentUserApplied
    currentUserHeldApplication {
      id
      releaseAt
    }
    startup {
      id
      name
    }
  }
}
""".strip()

_EXTRACT_CARDS_JS = """
() => {
  const results = [];
  const seen = new Set();

  const anchors = document.querySelectorAll('a[href*="/jobs/"]');
  for (const anchor of anchors) {
    const href = anchor.getAttribute('href') || '';
    const match = href.match(/\\/jobs\\/(\\d+)(?:-[^/?#]+)?/);
    if (!match) continue;

    const id = match[1];
    if (seen.has(id)) continue;
    seen.add(id);

    const card = anchor.closest('[data-test="StartupResult"], [data-test="JobSearchResult"], div[class*="job"], li') || anchor.parentElement;
    const title = (anchor.textContent || '').trim();
    let company = '';
    if (card) {
      const companyEl = card.querySelector('[data-test="StartupName"], h2 a, h2, a[href*="/company/"]');
      if (companyEl && companyEl !== anchor) {
        company = (companyEl.textContent || '').trim();
      }
    }
    const timeEl = card ? card.querySelector('time, [data-test*="posted"], span[class*="date"]') : null;
    const posted_at = timeEl ? (timeEl.getAttribute('datetime') || timeEl.textContent || '').trim() : '';

    const fullUrl = href.startsWith('http') ? href : `https://wellfound.com${href.split('?')[0]}`;
    results.push({
      id,
      title: title || `Job ${id}`,
      company,
      url: fullUrl,
      posted_at,
    });
  }
  return results;
}
"""


def build_search_url(filters: dict[str, Any], page_num: int = 1) -> str:
    """Build a Wellfound job search URL from config filters."""
    role = "-".join((filters.get("role") or "").strip("/ ").lower().split())
    location = (filters.get("location") or "").strip().strip("/")
    extra = filters.get("extra_params") or {}

    if role and location and location.lower() != "remote":
        base = f"https://wellfound.com/role/l/{role}/{location}"
    elif role:
        base = f"https://wellfound.com/role/r/{role}"
    else:
        base = "https://wellfound.com/jobs"

    params: list[tuple[str, str]] = []
    if extra.get("remote") or location.lower() == "remote":
        params.append(("remote", "true"))
    for job_type in extra.get("job_types") or []:
        params.append(("job_types[]", str(job_type)))
    if page_num > 1:
        params.append(("page", str(page_num)))

    if not params:
        return base
    return f"{base}?{urlencode(params)}"


_SECURITY_CHECK_MARKERS = ("security check", "just a moment", "captcha-delivery", "challenges.cloudflare.com")


def is_security_check_body(body: str | None) -> bool:
    """True when a non-JSON HTML body is a bot challenge (DataDome / Cloudflare), not an API error."""
    low = (body or "").lower()
    if not low:
        return False
    if '"data"' in low[:200] or '"errors"' in low[:200]:
        return False
    return any(m in low for m in _SECURITY_CHECK_MARKERS) or "<html" in low


def is_logged_in(page: Page) -> bool:
    """Check whether the current Wellfound session appears authenticated."""
    if "/login" in (page.url or "").lower():
        return False
    login_links = page.locator('a:has-text("Log in"), a[href*="/login"], button:has-text("Log in")')
    return login_links.count() == 0


def check_datadome_challenge(
    page: Page,
    keywords: list[str] | None = None,
) -> tuple[bool, str]:
    """Navigate to /jobs and check visible text, title, and CAPTCHA iframes for DataDome blocks."""
    challenge_terms = [
        k.lower()
        for k in (keywords or ["captcha", "verify you are human", "access denied", "just a moment"])
    ]
    page.goto("https://wellfound.com/jobs", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    title = (page.title() or "").strip()
    visible = (page.inner_text("body") or "").lower()
    has_captcha_iframe = (
        page.locator('iframe[src*="captcha-delivery.com"], iframe[src*="challenges.cloudflare.com"]').count() > 0
    )
    if has_captcha_iframe:
        return True, f"CAPTCHA iframe detected on {page.url} (title={title})"
    for term in challenge_terms:
        if term in title.lower() or term in visible:
            return True, f"Matched '{term}' in visible text on {page.url} (title={title})"
    return False, f"page_title={title}"


def search_jobs(page: Page, filters: dict[str, Any]) -> list[dict[str, str]]:
    """Scrape Wellfound job cards across up to max_pages and return deduplicated listings."""
    max_pages = max(1, int(filters.get("max_pages", 1)))
    collected: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for page_num in range(1, max_pages + 1):
        url = build_search_url(filters, page_num=page_num)
        logger.info("Scraping Wellfound page %d: %s", page_num, url)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)

        try:
            page.wait_for_selector('a[href*="/jobs/"]', timeout=10000)
        except Exception:
            logger.warning("No job links rendered on page %d; stopping pagination.", page_num)
            break

        cards: list[dict[str, str]] = page.evaluate(_EXTRACT_CARDS_JS)
        added_this_page = 0
        for card in cards:
            job_id = str(card.get("id") or "").strip()
            if not job_id or job_id in seen_ids:
                continue
            seen_ids.add(job_id)
            collected.append(card)
            added_this_page += 1

        logger.info("Found %d new jobs on page %d (total=%d)", added_this_page, page_num, len(collected))
        if added_this_page == 0:
            break

    return collected


def _run_graphql(
    page: Page | None,
    operation_name: str,
    query: str | None,
    variables: dict[str, Any],
    external_client: Any = None,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Dispatch GraphQL via WellfoundExternalClient if provided, otherwise in-page fetch."""
    if external_client is not None:
        try:
            return external_client.graphql(
                operation_name,
                query,
                variables,
                operation_id=operation_id,
            )
        except TypeError:
            return external_client.graphql(operation_name, query, variables)
    if page is None:
        raise ValueError("Either page or external_client must be provided.")
    return graphql(
        page=page,
        operation_name=operation_name,
        query=query,
        variables=variables,
        operation_id=operation_id,
    )


def list_ongoing_applications(
    page: Page | None,
    external_client: Any = None,
    max_pages: int = 12,
) -> list[dict[str, Any]]:
    """Return the account's active (Ongoing) Wellfound applications, newest first.

    Each item: id, job_listing_id, title, company, status, created_at (unix ts),
    archived. Read-only — used to build the review list of old applications and to
    verify the active-application cap; never withdraws anything.
    """
    out: list[dict[str, Any]] = []
    for page_num in range(1, max(1, max_pages) + 1):
        payload = _run_graphql(
            page=page,
            operation_name="OngoingApplicationList",
            query="",
            variables={"page": page_num},
            external_client=external_client,
            operation_id=ONGOING_APPLICATION_LIST_OP_ID,
        )
        conn = ((payload.get("data") or {}).get("talent") or {}).get("ongoingJobApplications") or {}
        edges = conn.get("edges") or []
        if not edges:
            break
        for edge in edges:
            node = (edge or {}).get("node") or {}
            listing = node.get("jobListing") or {}
            startup = node.get("startup") or {}
            out.append(
                {
                    "id": str(node.get("id") or ""),
                    "job_listing_id": str(listing.get("id") or ""),
                    "title": str(listing.get("title") or ""),
                    "company": str(startup.get("name") or ""),
                    "status": str(node.get("status") or ""),
                    "created_at": int(node.get("createdAt") or 0),
                    "archived": bool(node.get("archived")),
                }
            )
        if len(edges) < 10:
            break
    return out


def get_ongoing_applications_count(
    page: Page | None,
    external_client: Any = None,
    max_pages: int = 12,
) -> int:
    """Count total active Ongoing applications on Wellfound via OngoingApplicationList persisted query."""
    return len(list_ongoing_applications(page, external_client=external_client, max_pages=max_pages))


def get_application_modal(
    page: Page | None,
    job_id: str,
    external_client: Any = None,
) -> dict[str, Any]:
    """Fetch startup_id, eligibility/qualification blockers, and questions for a Wellfound job."""
    payload = _run_graphql(
        page=page,
        operation_name="JobApplicationModal",
        query=JOB_APPLICATION_MODAL_QUERY,
        variables={"jobListingId": str(job_id)},
        external_client=external_client,
        operation_id=JOB_APPLICATION_MODAL_OP_ID,
    )
    listing = (payload.get("data") or {}).get("jobListing") or {}
    if not listing:
        raise ValueError(f"JobApplicationModal returned empty jobListing for job_id={job_id}")

    startup = listing.get("startup") or {}
    qual = listing.get("currentUserQualificationReport") or {}
    questions = listing.get("questions") or listing.get("jobListingQuestions") or []
    return {
        "startup_id": str(startup.get("id") or ""),
        "startup_name": str(startup.get("name") or ""),
        "title": str(listing.get("title") or ""),
        "offsite_url": listing.get("offsiteListingUrl"),
        "already_applied": bool(listing.get("currentUserApplied", False)),
        "candidate_note_required": bool(listing.get("candidateNoteRequired", False)),
        "ai_assessment_required": bool(
            listing.get("aiAssessmentRequired", False)
            and not listing.get("currentUserCompletedRequiredAiAssessment", False)
        ),
        "qualification_errors": list(qual.get("errors") or []),
        "questions": questions,
        "question_sets": list(listing.get("applicationQuestionSets") or []),
    }


def _normalize_option_value(opt: Any) -> tuple[str, str, str | None]:
    """Return (match_label, submit_value, option_id) for string or object GraphQL option entries."""
    if isinstance(opt, dict):
        if "option" in opt:
            label = str(opt.get("option") or "")
            opt_id = str(opt.get("id") or label)
            return label.strip().lower(), label, opt_id
        label = str(opt.get("label") or opt.get("name") or opt.get("value") or opt.get("id") or "")
        value = str(opt.get("value") or opt.get("id") or label)
        return label.strip().lower(), value, None
    text = str(opt)
    return text.strip().lower(), text, None


def _coerce_question_value(raw_val: str, kind: str) -> str:
    """Coerce free-text answer into NUMBER or DATE format when required by Wellfound."""
    kind_u = (kind or "").upper()
    val = raw_val.strip()
    if kind_u == "NUMBER":
        m = re.search(r"\d[\d,]*", val)
        if m:
            return m.group(0).replace(",", "")
    elif kind_u == "DATE":
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", val):
            from datetime import date
            return date.today().isoformat()
    return val


def _wellfound_builtin_fallback(q_text: str, profile: dict[str, Any] | None = None) -> str | None:
    """Answer Wellfound's recurring built-in questions strictly from the selected candidate's profile.

    Never reads repo-root ``profile.json`` or emits owner biography for non-owner candidates.
    """
    from core.common.form_filler import essay_fallback

    prof = profile or {}

    def field(*keys: str) -> str | None:
        for key in keys:
            val = str(prof.get(key) or "").strip()
            if val:
                return val
        return None

    ql = q_text.lower().strip()
    if "phone" in ql:
        return field("phone")
    if "linkedin" in ql:
        return field("linkedin")
    if "github" in ql:
        return field("github")
    if any(k in ql for k in ("portfolio", "website", "personal site", "public artifact")):
        return field("website", "portfolio")
    if "preferred name" in ql or "typing my name" in ql or "type your name" in ql or "i confirm that the information provided" in ql:
        return field("fullName", "preferredName")

    home_country = str(prof.get("country") or "").strip().lower()
    if "legally permitted to work" in ql or "legally authorized to work" in ql:
        if any(t in ql for t in ("united states", "u.s.", " u s ", "the us")):
            if prof.get("usAuthorized") is True:
                return "Yes"
            if prof.get("usAuthorized") is False:
                return "No"
        return None

    if "b2b" in ql or "contractor" in ql or "independent contractor" in ql:
        return "Yes" if prof.get("openToContract") is True else None
    if "experience building ai" in ql:
        return None
    if "referred" in ql:
        if prof.get("referred") is True:
            return "Yes"
        if prof.get("referred") is False:
            return "No"
        return None
    if "live in the listed location" in ql:
        if home_country:
            return "Yes" if home_country in ql else "No"
        return None

    if ql.startswith("why ") or "why are you interested" in ql:
        if not prof.get("candidateId"):
            return None
        return generate_cover_letter(role=str(prof.get("headline") or "Engineer"), profile=prof)
    if any(k in ql for k in ("metric", "claude", "cursor", "v0", "decided not to automate", "tell us about a time")):
        return None
    return essay_fallback(q_text, profile=prof)


def answer_questions(
    questions: list[dict[str, Any]],
    answer_bank: dict[str, str],
    answers_path: str | None = "answers.json",
    profile: dict[str, Any] | None = None,
    missing_out: list[str] | None = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Match screening questions against answer_bank; record unknowns and block if required."""
    all_required_answered = True
    answers_payload: list[dict[str, Any]] = []

    from core.common.form_filler import _option_matches

    for question in questions:
        q_id = str(question.get("id") or "")
        q_text = str(question.get("question") or "").strip()
        required = bool(question.get("required", False))
        kind = str(question.get("kind") or question.get("type") or "")
        options = question.get("options") or []

        if not q_id or not q_text:
            continue

        matched_answer = lookup(q_text, answer_bank) or _wellfound_builtin_fallback(q_text, profile=profile)
        if matched_answer is None:
            # Fall back to the shared deterministic answer rules (salary/compensation,
            # location, work authorisation, Yes/No screening) so Wellfound's screening
            # questions benefit from the same resolver as the browser form fillers.
            try:
                from core.common.form_filler import resolve_field_answer

                matched_answer = resolve_field_answer(q_text, answer_bank, profile or {})
            except Exception:
                matched_answer = None
        if matched_answer is not None:
            entry: dict[str, Any] = {"jobListingQuestionId": q_id}
            if options:
                opt_map = {_lbl: (_val, _oid) for _lbl, _val, _oid in (_normalize_option_value(opt) for opt in options)}
                norm_ans = matched_answer.strip().lower()
                picked = opt_map.get(norm_ans)
                if not picked:
                    for opt_lbl, opt_pair in opt_map.items():
                        if opt_lbl and (norm_ans.startswith(opt_lbl) or opt_lbl in norm_ans or _option_matches(opt_lbl, norm_ans)):
                            picked = opt_pair
                            break
                if picked:
                    submit_val, opt_id = picked
                    entry["answer"] = submit_val
                    if opt_id is not None:
                        entry["jobListingQuestionOptionId"] = opt_id
                elif required:
                    record_unknown(f"{q_text} [options: {', '.join(opt_map.keys())}]", answer_bank, path=answers_path)
                    if missing_out is not None:
                        missing_out.append(q_text)
                    all_required_answered = False
                    continue
                else:
                    continue
            else:
                entry["answer"] = _coerce_question_value(matched_answer, kind)
            answers_payload.append(entry)
            continue

        record_unknown(q_text, answer_bank, path=answers_path)
        if required:
            if missing_out is not None:
                missing_out.append(q_text)
            all_required_answered = False

    return all_required_answered, answers_payload


def build_application_payload(
    job_id: str,
    startup_id: str,
    answers: list[dict[str, str]],
    cover: str = "",
) -> dict[str, Any]:
    """Construct the CreateJobApplicationInput variables dict matching Wellfound's live schema."""
    input_obj: dict[str, Any] = {
        "jobListingId": str(job_id),
        "startupId": str(startup_id),
        "userNote": cover or "",
        "customQuestionAnswers": answers,
        "questionResponseSets": [],
    }
    return {"input": input_obj}


def submit_application(
    page: Page | None,
    job_id: str,
    startup_id: str,
    answers: list[dict[str, str]],
    cover: str = "",
    external_client: Any = None,
) -> dict[str, Any]:
    """Execute CreateJobApplication mutation and return {success, application_id, errors}."""
    variables = build_application_payload(
        job_id=job_id,
        startup_id=startup_id,
        answers=answers,
        cover=cover,
    )
    payload = _run_graphql(
        page=page,
        operation_name="CreateJobApplication",
        query=CREATE_JOB_APPLICATION_MUTATION,
        variables=variables,
        external_client=external_client,
        operation_id=CREATE_JOB_APPLICATION_OP_ID,
    )
    data = payload.get("data") or {}
    # Support both live alias `jobListing: createJobApplication` and legacy `createJobApplication`
    result = data.get("jobListing") or data.get("createJobApplication") or {}
    errors = result.get("errors") or []
    held = result.get("currentUserHeldApplication") or {}
    job_app = result.get("jobApplication") or {}
    application_id = str(held.get("id") or job_app.get("id") or result.get("id") or "")
    applied_flag = bool(result.get("currentUserApplied", False) or held.get("id") or job_app.get("id"))

    success = applied_flag and not errors
    return {
        "success": success,
        "application_id": application_id,
        "errors": errors,
    }


def apply_to_job(
    page: Page | None,
    job_id: str,
    answer_bank: dict[str, str],
    cover: str = "",
    send: bool = False,
    answers_path: str | None = "answers.json",
    external_client: Any = None,
    cover_letter_only: bool = True,
    profile: dict[str, Any] | None = None,
    csv_path: str | Path = "applications.csv",
) -> dict[str, Any]:
    """Orchestrate blocker checks, cover-letter check, questions, and optional submission."""
    try:
        modal = get_application_modal(page, job_id=job_id, external_client=external_client)
    except (GraphQLHTTPError, GraphQLQueryError, ValueError) as exc:
        # A 403 HTML "Security Check" page is a platform-level DataDome block: every
        # remaining job would fail the same way, so tell the runner to stop the batch
        # instead of burning the whole queue against a challenge page.
        if isinstance(exc, GraphQLHTTPError) and exc.status in (403, 429) and is_security_check_body(exc.body):
            logger.error("Wellfound security check (HTTP %s) on job %s — pausing Wellfound.", exc.status, job_id)
            return {
                "status": "blocked",
                "reason": f"wellfound_security_check_http_{exc.status}",
                "application_id": "",
                "company": "",
                "payload": None,
            }
        logger.error("Failed to load modal for Wellfound job %s: %s", job_id, exc)
        return {
            "status": "failed",
            "reason": str(exc),
            "application_id": "",
            "company": "",
            "payload": None,
        }

    startup_id = modal["startup_id"]
    company = modal["startup_name"]
    title = modal.get("title") or "software engineering"

    _gate = company_guard_reason(company, csv_path, title=title)
    if _gate:
        return {
            "status": "skipped",
            "reason": _gate,
            "application_id": "",
            "company": company,
            "payload": None,
        }

    if not startup_id:
        return {
            "status": "failed",
            "reason": "Missing startup_id in JobApplicationModal response",
            "application_id": "",
            "company": company,
            "payload": None,
        }

    # Skip unavailable, already applied, external ATS, AI-assessment-gated, or red-blocker jobs
    if modal["already_applied"]:
        return {
            "status": "skipped",
            "reason": "already_applied",
            "application_id": "",
            "company": company,
            "payload": None,
        }
    if modal["offsite_url"]:
        return {
            "status": "skipped",
            "reason": "unavailable_offsite_ats",
            "application_id": "",
            "company": company,
            "offsite_url": str(modal["offsite_url"]),
            "payload": None,
        }
    if modal["ai_assessment_required"]:
        return {
            "status": "skipped",
            "reason": "unavailable_ai_assessment_required",
            "application_id": "",
            "company": company,
            "payload": None,
        }
    if modal["qualification_errors"]:
        err_list = ", ".join(str(e) for e in modal["qualification_errors"])
        return {
            "status": "skipped",
            "reason": f"red_qualification_blocker: {err_list}",
            "application_id": "",
            "company": company,
            "payload": None,
        }

    has_required_questions = any(bool(q.get("required")) for q in modal["questions"]) or bool(
        modal["question_sets"]
    )
    # `cover_letter_only` originally skipped every listing with required custom questions
    # before consulting the answer bank, so jobs we could actually answer were dropped.
    # The shared question-answering helper already lives in this module (there is no
    # browser form to fill for Wellfound — answers go in the GraphQL mutation), so try it
    # first and only return the deterministic `has_custom_questions` skip when required
    # questions remain unanswered or the listing uses opaque applicationQuestionSets.
    missing_questions: list[str] = []
    all_required, answers_payload = answer_questions(
        modal["questions"],
        answer_bank=answer_bank,
        answers_path=answers_path,
        profile=profile,
        missing_out=missing_questions,
    )
    if cover_letter_only and (modal["question_sets"] or (has_required_questions and not all_required)):
        logger.info("Skipping Wellfound job %s: has_custom_questions_cover_letter_only", job_id)
        return {
            "status": "skipped",
            "reason": "has_custom_questions_cover_letter_only",
            "application_id": "",
            "company": company,
            "payload": None,
        }

    if not all_required:
        missing = missing_questions or [
            str(q.get("question") or "").strip()
            for q in modal["questions"]
            if q.get("required")
        ]
        reason = f"unanswered_required_question: {'; '.join(missing)}"
        logger.info("Skipping Wellfound job %s: %s", job_id, reason)
        return {
            "status": "skipped",
            "reason": reason,
            "application_id": "",
            "company": company,
            "payload": None,
        }

    effective_cover = cover
    if not effective_cover and (modal["candidate_note_required"] or cover_letter_only):
        effective_cover = generate_cover_letter(company=company or "your team", role=title, profile=profile)

    payload = build_application_payload(
        job_id=job_id,
        startup_id=startup_id,
        answers=answers_payload,
        cover=effective_cover,
    )

    if not send:
        return {
            "status": "ready",
            "reason": "dry_run",
            "application_id": "",
            "company": company,
            "payload": payload,
        }

    try:
        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "url": getattr(page, "url", ""), "application_id": ""}
        submit_res = submit_application(
            page=page,
            job_id=job_id,
            startup_id=startup_id,
            answers=answers_payload,
            cover=effective_cover,
            external_client=external_client,
        )
    except (GraphQLHTTPError, GraphQLQueryError) as exc:
        if isinstance(exc, GraphQLHTTPError) and exc.status in (403, 429) and is_security_check_body(exc.body):
            logger.error("Wellfound security check (HTTP %s) during submit for job %s — pausing Wellfound.", exc.status, job_id)
            return {
                "status": "blocked",
                "reason": f"wellfound_security_check_http_{exc.status}",
                "application_id": "",
                "company": company,
                "payload": payload,
            }
        if "maximum number of active applications" in str(exc).lower():
            # Wellfound account cap (e.g. 275 active applications) — an account state,
            # not a broken form. Mark it as a cap skip so the runner can switch to
            # read-only offsite harvesting instead of hammering submit.
            logger.warning("Wellfound active-application cap reached for job %s.", job_id)
            return {
                "status": "cap",
                "reason": f"wellfound_active_application_cap: {exc}",
                "application_id": "",
                "company": company,
                "payload": payload,
            }
        logger.error("Failed to submit Wellfound job %s: %s", job_id, exc)
        return {
            "status": "failed",
            "reason": str(exc),
            "application_id": "",
            "company": company,
            "payload": payload,
        }

    if submit_res["success"]:
        return {
            "status": "submitted",
            "reason": "",
            "application_id": submit_res["application_id"],
            "company": company,
            "payload": payload,
        }

    err_msg = "; ".join(
        f"{e.get('field', 'error')}: {e.get('message', e)}" for e in submit_res["errors"]
    ) or "Unknown submission error"
    return {
        "status": "failed",
        "reason": err_msg,
        "application_id": "",
        "company": company,
        "payload": payload,
    }


def extract_job_id_from_url(url: str) -> str | None:
    """Extract numeric Wellfound job ID from a job URL."""
    match = re.search(r"/jobs/(\d+)", url)
    return match.group(1) if match else None
