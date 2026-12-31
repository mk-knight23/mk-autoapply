"""ZipRecruiter split-pane Quick Apply / 1-Click Apply Playwright driver."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from playwright.sync_api import Error as PlaywrightError, Locator, Page

from core.common.lifecycle import paused_before_submit
from core.common import evidence
from core.common.answers import lookup, record_unknown
from core.common.company_guard import claim_for_application as company_claim, guard_reason as company_guard_reason
from core.common.cover_letters import generate as generate_cover_letter
from core.common.form_filler import _option_matches, essay_fallback, never_skip_text_allowed
from core.common.lifecycle import extract_visible_validation_error
from core.common.logger import get_logger
from core.common.resumes import select_resume_for_job
from core.common.tab_registration import new_driver_tab

logger = get_logger(__name__)

_PROFILE_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "firstName": ("first name", "given name", "fname", "first_name"),
    "lastName": ("last name", "family name", "lname", "surname", "last_name"),
    "fullName": ("full name", "your name", "name"),
    "email": ("email", "e-mail"),
    "phone": ("phone", "mobile", "cell"),
    "city": ("city", "location", "zip", "postal"),
    "country": ("current country", "country"),
    "currentCompany": ("current company",),
    "currentTitle": ("current title",),
    "linkedin": ("linkedin",),
    "github": ("github",),
    "website": ("website", "portfolio"),
}

_CF_MARKERS = (
    "just a moment",
    "verify you are human",
    "checking your browser before accessing",
    "cf-turnstile",
)


def extract_job_id_from_url(url: str) -> str:
    """Extract a stable job ID from a ZipRecruiter job URL."""
    match = re.search(r"(?:jid=|lk=|/jobs/[^/]+/|/k/)([A-Za-z0-9_-]+)", url)
    if match:
        return match.group(1)
    return re.sub(r"[^A-Za-z0-9_-]+", "_", url)[-32:]


def build_search_url(
    keywords: str = "AI Engineer",
    location: str = "United States",
    page_num: int = 1,
    remote_only: bool = True,
) -> str:
    """Build a ZipRecruiter search URL using /jobs-search/{page} pagination."""
    base = "https://www.ziprecruiter.com/jobs-search"
    if page_num > 1:
        base = f"{base}/{int(page_num)}"
    loc = location.strip()
    if loc.lower() == "remote":
        loc = "United States"
        remote_only = True
    query: dict[str, str] = {"search": keywords}
    if loc:
        query["location"] = loc
    if remote_only:
        query["refine_by_location_type"] = "remote"
    return f"{base}?{urlencode(query)}"


def is_cloudflare_challenge(page: Page) -> bool:
    """Return True if the page currently renders a Cloudflare human verification challenge."""
    try:
        title = (page.title() or "").lower()
        if "just a moment" in title or "attention required" in title:
            return True
        body = (page.inner_text("body") or "")[:2000].lower()
        return any(marker in body for marker in _CF_MARKERS)
    except Exception:
        return False


def _job_dedupe_key(title: str, company: str) -> str:
    raw = f"{title.strip().lower()}|{company.strip().lower()}"
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def search_jobs(
    page: Page,
    keywords: str = "AI Engineer",
    location: str = "United States",
    max_pages: int = 5,
    remote_only: bool = True,
    quick_apply_only: bool = False,
) -> list[dict[str, str]]:
    """Search ZipRecruiter split-pane listings and return deduplicated job cards."""
    collected: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for page_num in range(1, max(1, int(max_pages)) + 1):
        url = build_search_url(keywords=keywords, location=location, page_num=page_num, remote_only=remote_only)
        logger.info("Searching ZipRecruiter page %d: %s", page_num, url)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        if is_cloudflare_challenge(page):
            logger.warning("Cloudflare challenge encountered on page %d; stopping.", page_num)
            break

        try:
            page.wait_for_selector(
                'article, [data-testid="job-card"], a[href*="jid="]',
                timeout=10000,
            )
        except Exception:
            logger.warning("No ZipRecruiter job cards found on page %d; stopping.", page_num)
            break

        cards: list[dict[str, Any]] = page.evaluate(
            """
            () => {
              const out = [];
              const articleEls = Array.from(document.querySelectorAll('article, [data-testid="job-card"]'));
              for (let idx = 0; idx < articleEls.length; idx++) {
                const c = articleEls[idx];
                const titleBtn = c.querySelector('[data-testid="job-card-activation"]');
                const anchor = c.querySelector('a[href*="jid="], a[href*="/jobs/"]');
                const title = (titleBtn?.innerText || anchor?.textContent || '').trim();
                const compEl = c.querySelector('[data-testid="job-card-company"], a[href*="/co/"], span[class*="company"]');
                const company = (compEl?.innerText || '').trim();
                const href = anchor?.href || location.href;
                const text = (c.innerText || '').toLowerCase();
                const hasOneClick = text.includes('1-click apply') || text.includes('quick apply');
                if (title) {
                  out.push({ idx, title, company, url: href, hasOneClick });
                }
              }
              return out;
            }
            """
        )

        added = 0
        for card in cards:
            if quick_apply_only and not card.get("hasOneClick"):
                continue
            title = str(card.get("title") or "").strip()
            company = str(card.get("company") or "").strip()
            href = str(card.get("url") or url)
            jid = extract_job_id_from_url(href) if "jid=" in href else _job_dedupe_key(title, company)
            if not jid or jid in seen_ids:
                continue
            seen_ids.add(jid)
            collected.append(
                {
                    "id": jid,
                    "title": title or f"ZipRecruiter Job {jid}",
                    "company": company,
                    "url": href,
                    "hasOneClick": str(bool(card.get("hasOneClick"))),
                }
            )
            added += 1

        if added == 0 and not cards:
            break

    return collected


def _match_profile(label_text: str, profile: dict[str, Any]) -> str | None:
    lowered = label_text.lower()
    for key, keywords in _PROFILE_FIELD_MAP.items():
        if any(kw in lowered for kw in keywords):
            val = str(profile.get(key) or "").strip()
            if val:
                return val
    return None


def _essay_fallback(label_text: str, company: str = "", job_title: str = "") -> str | None:
    low = label_text.lower()
    if any(
        k in low
        for k in (
            "describe",
            "why are you interested",
            "why are you applying",
            "why do you want",
            "why are you looking",
            "what interests you",
            "what excites you",
            "what inspired",
            "what aspects",
            "good candidate",
            "good fit",
            "strong fit",
            "makes you a",
            "explain your experience",
            "closely match",
            "skills, talents",
            "tell us about",
            "anything else",
            "additional information",
            "additional comments",
            "cover letter",
        )
    ):
        return generate_cover_letter(company=company or "your team", role=job_title or "AI Engineer")
    return None


def zr_date_question_kind(name_attr: str, label_text: str) -> str:
    """Return 'start'/'today' when a ZipRecruiter screening text input is really a date picker.

    The modal renders start-date questions as a plain textbox (`available_start_date`,
    `date_available`, `startDate`) next to a "Pick a date" widget; typing "Immediately"
    leaves the React date state empty and silently blocks Continue.
    """
    low_lbl = (label_text or "").strip().lower()
    if "year" in low_lbl:
        return ""
    nm = (name_attr or "").strip().lower()
    if nm in {"available_start_date", "date_available", "startdate", "start_date", "available_date"}:
        return "start"
    if "date" in low_lbl and "today" in low_lbl:
        return "today"
    if any(k in low_lbl for k in (
        "when can you start", "date available", "earliest start date", "available start date",
        "when are you available", "date you can start", "earliest date you can start",
        "date would you be available", "date are you available",
    )):
        return "start"
    return ""


def zr_date_candidates(today: date | None = None) -> list[str]:
    """Date strings to try for a ZipRecruiter date-picker input, US format first."""
    d = today or date.today()
    return [d.strftime("%m/%d/%Y"), d.strftime("%Y-%m-%d"), d.strftime("%m/%d/%y")]


def zr_seed_matches_answer(seed_val: str, resolved: str) -> bool:
    """Loose equality for a pre-filled modal value against the verified answer."""
    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", (s or "")).strip().strip("*").strip().lower()
    a, b = _norm(seed_val), _norm(resolved)
    if not a or not b:
        return False
    return a == b or a in b or b in a


_ZR_COMBO_PLACEHOLDERS = {
    "select", "select...", "select one", "select an option",
    "choose", "choose...", "choose one", "\u00a0",
}


def zr_combobox_selected(button_text: str, ans_low: str) -> bool:
    """Return True when a ZipRecruiter combobox trigger already shows the target answer."""
    cleaned = (button_text or "").strip().lower()
    if not cleaned or cleaned in _ZR_COMBO_PLACEHOLDERS:
        return False
    return bool(ans_low and _option_matches(cleaned, ans_low))


def _zr_resolve_modal_label(
    label: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    company: str = "",
    job_title: str = "",
) -> str | None:
    """Resolve a modal field label via the shared resolver plus ZipRecruiter label aliases."""
    label_clean = re.sub(r"\s+", " ", (label or "")).strip().strip("*").strip()
    if not label_clean:
        return None
    try:
        from core.common.form_filler import resolve_field_answer
    except Exception:
        resolve_field_answer = None  # type: ignore[assignment]
    if resolve_field_answer is not None:
        try:
            ans = resolve_field_answer(label_clean, answer_bank, profile, company=company, job_title=job_title)
            if ans is not None and str(ans).strip():
                return str(ans).strip()
        except Exception:
            pass
    low = label_clean.lower().strip(" *:")
    if "where are you located" in low or low in {"location", "current location", "your location"}:
        city = str(profile.get("city") or "").strip()
        state = str(profile.get("state") or "").strip()
        country = str(profile.get("country") or "").strip()
        if city and country:
            return f"{city}, {country}"
        return city or state or country or None
    if any(k in low for k in ("desired pay", "expected pay", "pay expectation", "desired compensation")):
        if resolve_field_answer is not None:
            try:
                ans = resolve_field_answer("desired salary", answer_bank, profile, company=company, job_title=job_title)
                if ans is not None and str(ans).strip():
                    return str(ans).strip()
            except Exception:
                pass
    try:
        hit = lookup(label_clean, answer_bank)
        if hit:
            return str(hit)
    except Exception:
        pass
    return None


def _zr_modal_field_unfilled(field: dict[str, Any]) -> bool:
    """True when a dumped modal field is empty / showing only a placeholder."""
    tag = str(field.get("tag") or "").lower()
    ftype = str(field.get("type") or "").lower()
    if ftype in {"hidden", "file", "submit", "checkbox", "radio"}:
        return False
    val = str(field.get("value") or "").strip()
    if tag == "button":
        return (not val) or val.lower() in _ZR_COMBO_PLACEHOLDERS or val.lower() in {"pick a date", "select date"}
    return not val


def _zr_modal_candidate_fields(fields: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Unfilled modal fields, preferring fields explicitly marked required."""
    unfilled = [
        (i, f) for i, f in enumerate(fields or []) if isinstance(f, dict) and _zr_modal_field_unfilled(f)
    ]
    required = [(i, f) for i, f in unfilled if f.get("required")]
    return required or unfilled


def _zr_modal_field_descriptor(field: dict[str, Any]) -> str:
    """Human-triageable name for a field that has no visible label.

    Historic rows all collapsed to the bare code ``custom_modal_fields`` because a
    label-less field was dropped from ``unresolved`` entirely.  Naming the field by
    its ``name``/``id``/``aria-label`` keeps the skip reason diagnosable.
    """
    for key in ("label", "aria_label", "placeholder", "name", "id"):
        val = re.sub(r"\s+", " ", str(field.get(key) or "")).strip().strip("*").strip()
        if val and val.lower() not in _ZR_COMBO_PLACEHOLDERS:
            return val[:90]
    return ""


def _zr_is_combobox_field(field: dict[str, Any]) -> bool:
    """True for ARIA combobox triggers (``<button role=combobox>`` or ``aria-haspopup``)."""
    tag = str(field.get("tag") or "").lower()
    ftype = str(field.get("type") or "").lower()
    role = str(field.get("role") or "").lower()
    haspopup = str(field.get("haspopup") or "").lower()
    if ftype == "combobox" or role == "combobox":
        return True
    return tag == "button" and haspopup in {"listbox", "menu", "true"}


def zr_modal_repair_plan(
    fields: list[dict[str, Any]],
    answer_bank: dict[str, str],
    profile: dict[str, Any] | None,
    company: str = "",
    job_title: str = "",
) -> tuple[list[tuple[int, str, str]], list[str]]:
    """Return (repairs, unresolved_labels) for unfilled visible modal fields.

    ``repairs`` is ``[(field_index, label, answer)]`` for fields the shared resolver can
    answer deterministically; ``unresolved_labels`` names the fields that still block the
    modal so the skip reason can carry a real question label.  ARIA combobox triggers are
    repairable: the apply pass opens the menu and selects the matching option, which is
    how screening dropdowns ("Are you authorized to work…?", "Highest level of
    education") used to stall the modal as an unanswerable ``custom_modal_fields`` skip.
    """
    prof = profile or {}
    repairs: list[tuple[int, str, str]] = []
    unresolved: list[str] = []
    for idx, field in _zr_modal_candidate_fields(fields or []):
        label = re.sub(r"\s+", " ", str(field.get("label") or "")).strip()
        label = label.strip("*").strip()
        if not label:
            label = str(field.get("aria_label") or "").strip().strip("*").strip()
        if not label:
            continue
        tag = str(field.get("tag") or "").lower()
        is_combo = _zr_is_combobox_field(field)
        ans = _zr_resolve_modal_label(label, answer_bank, prof, company=company, job_title=job_title)
        if not ans:
            unresolved.append(label)
            continue
        if tag == "button" and not is_combo:
            unresolved.append(label)
            continue
        repairs.append((idx, label, ans))
    return repairs, unresolved


def zr_modal_unanswered_reason(
    unresolved_labels: list[str],
    fields: list[dict[str, Any]] | None = None,
) -> str:
    """Name the first unfilled modal field label, falling back to the legacy code reason.

    When no labelled field was unresolved (the old opaque ``custom_modal_fields`` case),
    the first unfilled field is named by its ``name``/``id``/``aria-label`` so the skip
    reason can be triaged instead of collapsing every modal into one code.
    """
    for label in unresolved_labels or []:
        clean = re.sub(r"\s+", " ", str(label or "")).strip().strip("*").strip()
        if clean:
            return f"unanswered_required_question: {clean[:90]}"
    if fields:
        for _idx, field in _zr_modal_candidate_fields(list(fields)):
            hint = _zr_modal_field_descriptor(field)
            if hint:
                return f"unanswered_required_question: field {hint[:80]}"
    return "unanswered_required_question: custom_modal_fields"


def _zr_visible_options(page: Any) -> Any:
    """Visible option locator for an open ARIA listbox/menu."""
    return page.locator(
        '[role="listbox"] [role="option"]:visible, '
        '[role="listbox"] li:visible, '
        '[role="option"]:visible, '
        '[role="menuitem"]:visible'
    )


def _zr_pick_combobox_option(target: Any, page: Any, answer: str) -> bool:
    """Open a combobox trigger and click the option that matches ``answer``.

    Works for the Radix-style menus ZipRecruiter renders (click to open, options in a
    portal) and for searchable selects (options only render after typing).  Returns
    True only when an option was actually clicked.
    """
    if page is None:
        return False
    ans_low = (answer or "").strip().lower()
    if not ans_low:
        return False
    try:
        target.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        target.click(timeout=2500, force=True)
    except Exception:
        return False
    try:
        page.wait_for_timeout(400)
        try:
            if not (target.get_attribute("aria-expanded", timeout=800) or "") == "true":
                for key in ("ArrowDown", "Space"):
                    try:
                        target.focus()
                        page.keyboard.press(key)
                    except Exception:
                        break
                    page.wait_for_timeout(250)
                    if (target.get_attribute("aria-expanded", timeout=800) or "") == "true":
                        break
        except Exception:
            pass
        opts = _zr_visible_options(page)
        for _attempt in range(4):
            if opts.count() > 0:
                break
            page.wait_for_timeout(400)
            opts = _zr_visible_options(page)
        if opts.count() == 0:
            # Searchable select: the list renders only after typing a filter.
            try:
                page.keyboard.type(answer[:40], delay=15)
                page.wait_for_timeout(400)
                opts = _zr_visible_options(page)
            except Exception:
                pass
        for j in range(min(opts.count(), 120)):
            opt_el = opts.nth(j)
            try:
                opt_txt = (opt_el.inner_text() or "").strip().lower()
            except Exception:
                continue
            if opt_txt and _option_matches(opt_txt, ans_low):
                try:
                    opt_el.scroll_into_view_if_needed(timeout=1500)
                    opt_el.click(timeout=2500)
                    page.wait_for_timeout(200)
                    return True
                except Exception:
                    continue
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False
    except Exception:
        return False


def _zr_apply_modal_repairs(
    modal: Locator,
    fields: list[dict[str, Any]],
    repairs: list[tuple[int, str, str]],
) -> int:
    """Fill repaired modal fields via real DOM interactions; return how many stuck."""
    applied = 0
    modal_page = getattr(modal, "page", None)
    for idx, label, ans in repairs:
        field = fields[idx] if 0 <= idx < len(fields) and isinstance(fields[idx], dict) else {}
        tag = str(field.get("tag") or "").lower()
        ftype = str(field.get("type") or "").lower()
        try:
            target = modal.locator(f'[data-zr-repair="{idx}"]').first
            if target.count() == 0:
                continue
            if _zr_is_combobox_field(field):
                page_ref = modal_page if modal_page is not None else getattr(target, "page", None)
                if _zr_pick_combobox_option(target, page_ref, ans):
                    applied += 1
                continue
            if tag == "select":
                ok = False
                try:
                    target.select_option(label=ans)
                    ok = True
                except Exception:
                    opts = target.locator("option")
                    for j in range(opts.count()):
                        opt_txt = (opts.nth(j).inner_text() or "").strip()
                        if opt_txt and _option_matches(opt_txt.lower(), ans.strip().lower()):
                            target.select_option(label=opt_txt)
                            ok = True
                            break
                if ok:
                    applied += 1
                continue
            if tag not in {"input", "textarea"}:
                continue
            fill_val = ans
            low_lbl = label.lower()
            if ftype == "number" or (
                any(w in low_lbl for w in ("salary", "compensation", "hourly", "amount", "pay"))
                and "$" in fill_val
            ):
                digits = re.findall(r"\d[\d,]*", fill_val)
                if digits:
                    fill_val = digits[0].replace(",", "")
            target.fill(fill_val)
            applied += 1
        except Exception:
            continue
    return applied


def _fill_container_questions(
    container: Locator,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None,
    job_title: str = "",
    company: str = "",
) -> tuple[bool, str]:
    """Fill visible screening fields in a ZipRecruiter apply modal/form."""

    def _zr_dbg_dump(payload: dict[str, Any]) -> None:
        """Append a one-line DOM diagnostic for a failed screening control."""
        try:
            if not answers_path:
                return
            dump_path = Path(answers_path).parent / "zr_modal_dump.json"
            with dump_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False)[:6000] + "\n")
        except Exception:
            pass

    file_inputs = container.locator('input[type="file"]')
    resume_path = select_resume_for_job(job_title, profile)
    for idx in range(file_inputs.count()):
        fi = file_inputs.nth(idx)
        if resume_path and Path(resume_path).exists():
            fi.set_input_files(str(Path(resume_path).resolve()))
        elif fi.get_attribute("required") is not None:
            return False, "manual_upload_required"

    def _resolve_modal_answer(q_text: str) -> str | None:
        # ZipRecruiter question text arrives with trailing \r, stray asterisks and
        # appended helper sentences. Exact lookup then misses keys that ARE in the
        # bank, which is why questions like "Are you legally authorized to work in
        # the United States?" were skipped while the answer sat in answers.json.
        q_text = re.sub(r"\s+", " ", (q_text or "")).strip().strip("*").strip()
        low_q = q_text.lower().strip()
        exp_m = re.search(r"expected answer:\s*(.+)$", q_text, re.I)
        if exp_m:
            return exp_m.group(1).strip()
        # Work authorisation and sponsorship are asked in endless rewordings:
        # "without benefit of sponsorship", "require sponsorship to work in the US",
        # "immigration sponsorship for employment visa status". Enumerating keys is a
        # losing game, so resolve the family by intent. Order matters: the authorisation
        # branch must win over the sponsorship one for "...authorised... without
        # sponsorship?" questions, whose honest answer is No.
        if any(k in low_q for k in ("country you reside", "country in which you reside", "country of residence",
                                    "country you currently reside", "where you reside", "where you live")) and re.search(
            r"authori[sz]ed to work|legally (authori[sz]ed|eligible)|eligible to work|right to work|permitted to work", low_q
        ):
            # "In the country you reside in, are you currently authorized to work there?"
            # — resides in India and holds work rights there → Yes.
            return "Yes"
        if re.search(r"authori[sz]ed to work|legally (authori[sz]ed|eligible)|"
                     r"eligible to work|right to work|permitted to work", low_q):
            return "No"
        if re.search(r"sponsor|work visa|work permit|immigration", low_q):
            return "Yes"
        if "opt-in" in low_q or "opt in" in low_q or "email notifications" in low_q:
            return "No"
        if "relocat" in low_q:
            # "Are you open to relocation?" is the single most common ZR screener and is
            # answered in the bank, yet it kept surfacing as unanswered because the text
            # arrives with an appended hint sentence.
            return "Yes"
        if "opt-in to receive email notifications" in low_q or "refer.io terms" in low_q or "text consent" in low_q or "receiving text messages" in low_q or "text/sms" in low_q or "via sms" in low_q:
            return "No"
        if any(
            k in low_q
            for k in (
                "privacy policy",
                "privacy notice",
                "terms of service",
                "applicant’s statement",
                "applicant's statement",
                "i declare that all statements",
                "verify that i meet the minimum",
                "follow-up emails",
                "consent to the use of ai",
                "we request the following information",
                "built and shipped an llm",
                "ai agent-powered workflow",
            )
        ):
            return "Yes"
        if "form cc-305" in low_q or "disability" in low_q or "veteran" in low_q or "vevraa" in low_q:
            return "No"
        if any(k in low_q for k in ("are you related to anyone", "restrictions to employment", "have you worked for", "currently work for", "previously interviewed", "non-compete", "non compete", "employment agreement")):
            return "No"
        if any(k in low_q for k in ("applying for this role yourself",)):
            return "Applying for myself directly"
        if any(k in low_q for k in ("hands-on experience building", "hands-on experience with ai", "cli-driven", "built and shipped an llm", "in-person interview", "w2 only", "working on our w2")):
            return "Yes"
        if "where are you located" in low_q:
            c_city = str(profile.get("city") or "").strip()
            c_country = str(profile.get("country") or "").strip()
            if c_city and c_country:
                return f"{c_city}, {c_country}"
            if c_city or c_country:
                return c_city or c_country
            return None
        if "ai tools" in low_q or "automation platforms" in low_q or "toolkits and skills" in low_q:
            return "OpenAI GPT-4o, Anthropic Claude, Google Gemini, LangGraph, MCP, Cursor, Hugging Face, PyTorch, and FastAPI"
        if "favorite concept in machine learning" in low_q:
            return "Retrieval-Augmented Generation and Agentic Tool-Calling Workflows"
        if "authorized to work in the country" in low_q or "legally permitted to work" in low_q:
            return "No"
        # Country-named work authorization. The profile states the candidate's country of
        # record, so the truthful answer is derivable: yes where they live, no elsewhere.
        if any(k in low_q for k in ("authorized to work", "authorised to work", "legally authorized",
                                    "legally authorised", "eligible to work", "right to work",
                                    "work authorization", "work authorisation")) and "sponsor" not in low_q:
            home = str(profile.get("country") or "").strip().lower()
            if home == "india" and ("united states" in low_q or " in the us" in low_q or "u.s." in low_q):
                return "No"
            if home == "india" and "in india" in low_q:
                return "Yes"
        if "require sponsorship" in low_q or "need sponsorship" in low_q or "require visa sponsorship" in low_q:
            return "Yes"
        if "current or former employee of any government" in low_q or "government employee" in low_q:
            return "No"
        if "how did you hear" in low_q:
            return "ZipRecruiter"
        if "ethnic" in low_q or low_q == "race" or "race or ethnicity" in low_q:
            return "Asian"
        if "sex/gender" in low_q:
            return "Male"
        if "preferred method of contact" in low_q:
            return "Email"
        # Anything the ZR-specific chain above did not cover goes through the shared
        # resolver (guards, policy rules, Yes/No repair, profile, bank) before falling back
        # to a raw bank lookup — this is what answers clearance ("None" bug), visa-status,
        # residence and other families the bank barely keys.
        try:
            from core.common.form_filler import resolve_field_answer as _resolve_shared
            shared = _resolve_shared(q_text, answer_bank, profile, company=company, job_title=job_title)
            if shared is not None:
                return str(shared)
        except Exception:
            pass
        for cand in (q_text, q_text.split("?")[0] + "?", re.sub(r"\(.*?\)", "", q_text).strip()):
            hit = lookup(cand, answer_bank)
            if hit:
                return hit
        return _match_profile(q_text, profile) or essay_fallback(q_text, company=company, job_title=job_title)

    inputs = container.locator(
        'input[type="text"], input[type="email"], input[type="tel"], input[type="number"], textarea'
    )

    def _seed_matches_answer(seed_val: str, resolved: str) -> bool:
        return zr_seed_matches_answer(seed_val, resolved)

    def _date_question_kind(name_attr: str, low_lbl: str) -> str:
        return zr_date_question_kind(name_attr, low_lbl)

    def _fill_today_date(field: Locator) -> str:
        """Type today's date into a date-picker input, adapting to the accepted format."""
        for cand in zr_date_candidates():
            try:
                field.fill(cand)
                field.page.wait_for_timeout(120)
                if (field.input_value() or "").strip() == cand:
                    return cand
            except Exception:
                continue
        return ""

    for idx in range(inputs.count()):
        if idx >= inputs.count():
            break
        field = inputs.nth(idx)
        if not field.is_visible():
            continue
        seed = (field.input_value() or "").strip()
        fid = field.get_attribute("id") or ""
        label_text = field.get_attribute("aria-label") or field.get_attribute("placeholder") or ""
        if not label_text and fid:
            lbl = container.locator(f'label[for="{fid}"]')
            if lbl.count() > 0:
                label_text = (lbl.first.inner_text() or "").strip()
        low_lbl = label_text.lower()
        if "text messages" in low_lbl or "sms" in low_lbl:
            continue
        ftype = (field.get_attribute("type") or "").lower()
        if seed:
            # A pre-filled field is not automatically a correct field. ZipRecruiter's saved
            # contact block has carried a location string ("Pune, Maharashtra, India") in the
            # Email Address input, and because it was non-empty it was skipped, so Continue
            # rejected the form every time. Correct known contact fields when the seed does
            # not match the verified answer.
            if ftype == "email" and "@" not in seed:
                try:
                    field.fill(str(profile.get("email") or ""))
                except Exception:
                    pass
                continue
            if not label_text:
                continue
            val_seed = _resolve_modal_answer(label_text)
            if val_seed is None or _seed_matches_answer(seed, str(val_seed)):
                continue
            rewrite_lbl = low_lbl
            if "email" in rewrite_lbl or any(
                k in rewrite_lbl
                for k in ("first name", "last name", "full name", "your name", "address", "city",
                          "state", "postal", "zip", "phone", "linkedin", "portfolio", "website", "github")
            ):
                if ftype != "number":
                    try:
                        field.fill(str(val_seed))
                    except Exception:
                        pass
            continue
        if not label_text:
            continue

        val = _resolve_modal_answer(label_text)
        if val is not None:
            fill_val = str(val)
            date_kind = _date_question_kind(field.get_attribute("name") or "", low_lbl)
            if date_kind:
                # "When can you start?" / "Date available" / "Today's Date" are date-picker
                # inputs (textbox + Pick-a-date widget). Typing "Immediately" passes nothing
                # and silently blocks Continue, which was the top ZR skip reason.
                if _fill_today_date(field):
                    continue
            if ftype == "number" or (
                any(w in low_lbl for w in ("salary", "compensation", "hourly", "amount", "years"))
                and "$" in fill_val
            ):
                digits = re.findall(r"\d[\d,]*", fill_val)
                if digits:
                    fill_val = digits[0].replace(",", "")
            field.fill(fill_val)
        else:
            record_unknown(label_text, answer_bank, path=answers_path)
            is_req_txt = (
                field.get_attribute("required") is not None
                or field.get_attribute("aria-required") == "true"
            )
            if is_req_txt:
                if os.environ.get("MK_NEVER_SKIP") == "1" and never_skip_text_allowed(label_text, ftype):
                    try:
                        field.fill("N/A")
                        logger.info("[never-skip] ZR filled N/A: %r", label_text[:70])
                        continue
                    except Exception:
                        pass
                return False, f"unanswered_required_question: {label_text}"

    selects = container.locator("select")
    for idx in range(selects.count()):
        if idx >= selects.count():
            break
        sel = selects.nth(idx)
        if not sel.is_visible():
            continue
        fid = sel.get_attribute("id") or ""
        label_text = sel.get_attribute("aria-label") or ""
        if not label_text and fid:
            lbl = container.locator(f'label[for="{fid}"]')
            if lbl.count() > 0:
                label_text = (lbl.first.inner_text() or "").strip()
        if not label_text:
            continue
        ans = _resolve_modal_answer(label_text)
        zr_sel_ok = False
        if ans:
            ans_low = ans.strip().lower()
            try:
                sel.select_option(label=ans)
                zr_sel_ok = True
            except Exception:
                opts = sel.locator("option")
                for j in range(opts.count()):
                    opt_txt = (opts.nth(j).inner_text() or "").strip()
                    if opt_txt and _option_matches(opt_txt.lower(), ans_low):
                        try:
                            sel.select_option(label=opt_txt)
                            zr_sel_ok = True
                        except Exception:
                            pass
                        break
        else:
            record_unknown(label_text, answer_bank, path=answers_path)
        if not zr_sel_ok:
            try:
                from core.common.form_filler import _fallback_option_text
                _opts = sel.locator("option")
                _opt_texts = [(_opts.nth(j).inner_text() or "").strip() for j in range(_opts.count())]
                _fb = _fallback_option_text(_opt_texts, label_text, profile)
                if _fb:
                    sel.select_option(label=_fb)
                    zr_sel_ok = True
                    logger.info("[zr-fallback-select] %r -> %r", label_text[:60], _fb[:40])
            except Exception:
                pass
        if not zr_sel_ok and sel.get_attribute("required") is not None:
            return False, f"unanswered_required_question: {label_text}"

    # Handle visible radio groups inside fieldsets and [role="radiogroup"]
    fieldsets = container.locator('fieldset, [role="radiogroup"]')
    for idx in range(fieldsets.count()):
        if idx >= fieldsets.count():
            break
        fs = fieldsets.nth(idx)
        if not fs.is_visible():
            continue
        radios = fs.locator('input[type="radio"], [role="radio"]')
        if radios.count() == 0:
            continue
        already_checked = bool(
            fs.evaluate(
                """el => {
                  if ([...el.querySelectorAll('input[type="radio"]')].some(i => i.checked)) return true;
                  if ([...el.querySelectorAll('[role="radio"]')].some(r => r.getAttribute('aria-checked') === 'true')) return true;
                  return false;
                }"""
            )
        )
        if already_checked:
            continue
        q_text = str(
            fs.evaluate(
                """el => {
                  const leg = el.querySelector('legend');
                  if (leg && leg.innerText.trim()) return leg.innerText.trim();
                  const aria = (el.getAttribute('aria-label') || '').trim();
                  if (aria) return aria;
                  const lblId = el.getAttribute('aria-labelledby');
                  if (lblId) {
                    const target = document.getElementById(lblId);
                    if (target && target.innerText.trim()) return target.innerText.trim();
                  }
                  const prev = el.previousElementSibling;
                  if (prev && prev.innerText && prev.innerText.trim().length > 4) return prev.innerText.trim();
                  return '';
                }"""
            )
            or ""
        ).strip()
        if not q_text or q_text.lower() in {"yes", "no", "annually", "yearly", "hourly", "monthly"}:
            continue
        fs_text_low = (fs.inner_text() or "").lower()
        if "annually" in fs_text_low and "hourly" in fs_text_low:
            ans = "Annually"
        else:
            ans = _resolve_modal_answer(q_text)
        if ans:
            ans_low = ans.strip().lower()
            first_w = re.split(r"[\s,—-]+", ans_low)[0] if ans_low else ""
            targets = [ans_low]
            if first_w in {"yes", "no", "male", "india", "3", "email", "annually"} and first_w not in targets:
                targets.append(first_w)
            if ans_low == "yes":
                targets.extend(["i agree", "agree", "acknowledge", "consent", "open to relocat", "willing to relocat", "i am open"])
            elif ans_low == "no":
                targets.extend(["do not", "decline", "prefer not", "i am not", "not authorized", "require"])
            elif ans_low == "asian":
                targets.extend(["asian", "decline", "prefer not", "do not wish", "not to disclose"])
            clicked = bool(
                fs.evaluate(
                    """(el, targets) => {
                      const matchesTxt = (txt) => {
                        if (!txt) return false;
                        return targets.some(t => {
                          if (t === 'male') return /\\b(male|man)\\b/i.test(txt);
                          return txt === t || txt.startsWith(t + ' ') || txt.startsWith(t + ',') || txt.includes(t);
                        });
                      };
                      const roleRadios = [...el.querySelectorAll('[role="radio"], input[type="radio"]')];
                      for (const r of roleRadios) {
                        const lblId = r.getAttribute('aria-labelledby');
                        const lblEl = lblId ? document.getElementById(lblId) : null;
                        const forEl = r.id ? document.querySelector(`label[for="${r.id}"]`) : null;
                        const row = r.closest('label') || r.closest('div')?.parentElement;
                        const txt = ((lblEl?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.innerText || row?.innerText || '')).trim().toLowerCase();
                        if (matchesTxt(txt)) {
                          r.click();
                          return true;
                        }
                      }
                      const labels = [...el.querySelectorAll('label')];
                      for (const l of labels) {
                        const txt = (l.innerText || '').trim().toLowerCase();
                        if (matchesTxt(txt)) {
                          l.click();
                          return true;
                        }
                      }
                      return false;
                    }""",
                    targets,
                )
            )
            if clicked:
                continue
        # Fallback: binary/consent radio group without a curated answer — choose a
        # sensible rendered option so the form is not abandoned mid-application.
        try:
            from core.common.form_filler import _fallback_option_text
            _ropts = fs.evaluate(
                """el => [...el.querySelectorAll('[role=radio], input[type=radio]')].map(r => {
                    const lid = r.getAttribute('aria-labelledby');
                    const le = lid ? document.getElementById(lid) : null;
                    const forEl = r.id ? document.querySelector(`label[for="${r.id}"]`) : null;
                    return (le?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.closest('label')?.innerText || '').trim();
                }).filter(Boolean)"""
            ) or []
            _fb = _fallback_option_text([str(x) for x in _ropts], q_text, profile)
            if _fb:
                _fb_clicked = bool(fs.evaluate(
                    """(el, target) => {
                      const t = (target || '').trim().toLowerCase();
                      const txtOf = (r) => {
                        const lid = r.getAttribute('aria-labelledby');
                        const le = lid ? document.getElementById(lid) : null;
                        const forEl = r.id ? document.querySelector(`label[for="${r.id}"]`) : null;
                        return (le?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.closest('label')?.innerText || '').trim().toLowerCase();
                      };
                      for (const r of el.querySelectorAll('[role=radio], input[type=radio]')) { if (txtOf(r) === t) { r.click(); return true; } }
                      for (const l of el.querySelectorAll('label')) { if ((l.innerText || '').trim().toLowerCase() === t) { l.click(); return true; } }
                      return false;
                    }""", _fb))
                if _fb_clicked:
                    logger.info("[zr-fallback-radio] %r -> %r", q_text[:60], _fb[:40])
                    continue
        except Exception:
            pass
        record_unknown(q_text, answer_bank, path=answers_path)
        return False, f"unanswered_required_question: {q_text}"

    # Handle custom <button role="combobox" aria-label="..."> dropdowns inside ZipRecruiter modals
    _skip_aria = {
        "close",
        "continue",
        "submit",
        "save & exit",
        "cancel",
        "skip for now",
        "send a message",
        "clear",
        "clear input",
        "pick a date",
        "previous month",
        "next month",
        "today",
        "yes",
        "no",
        "annually",
        "yearly",
        "hourly",
        "monthly",
        "usd",
    }
    q_buttons = container.locator('button[role="combobox"][aria-label]:visible')
    page_ref = container.page
    total_qbtns = q_buttons.count()
    for idx in range(total_qbtns):
        if idx >= q_buttons.count():
            break
        qbtn = q_buttons.nth(idx)
        try:
            aria = (qbtn.get_attribute("aria-label", timeout=1500) or "").strip()
        except Exception:
            continue
        low_aria = aria.lower()
        if not aria or low_aria in _skip_aria or low_aria.startswith("clear ") or low_aria.startswith("choose "):
            continue
        if "text messages" in low_aria and "communication policy" not in low_aria:
            if (qbtn.get_attribute("aria-required") or "").lower() != "true":
                continue
        if "calendar" in low_aria:
            continue
        try:
            current_btn_txt = (qbtn.inner_text(timeout=1500) or "").strip()
        except Exception:
            continue
        if current_btn_txt and current_btn_txt.lower() not in _ZR_COMBO_PLACEHOLDERS:
            continue
        ans = _resolve_modal_answer(aria)
        if ans and low_aria in {"country", "phone country", "phone country code", "country code"}:
            # The "Country" combobox next to the Phone field is the phone country code;
            # the candidate's phone is a US number (+1), so the code must be United States.
            try:
                _ph = container.locator('input[name="phone"], input[type="tel"]').first
                if _ph.count() and (str(_ph.input_value() or "").strip().startswith("+1") or str(profile.get("phone") or "").startswith("+1")):
                    ans = "United States"
            except Exception:
                pass
        if not ans:
            record_unknown(aria, answer_bank, path=answers_path)
            return False, f"unanswered_required_question: {aria}"
        try:
            qbtn.scroll_into_view_if_needed(timeout=2000)
            qbtn.click(timeout=2500, force=True)
            page_ref.wait_for_timeout(400)
            # A click can land on an overlapping layer without expanding the menu; try
            # standard Radix/ARIA combobox trigger keys before falling back.
            try:
                for _key in ("ArrowDown", "Space", "Enter"):
                    if (qbtn.get_attribute("aria-expanded", timeout=800) or "") == "true":
                        break
                    qbtn.focus()
                    page_ref.keyboard.press(_key)
                    page_ref.wait_for_timeout(300)
            except Exception:
                pass
            opts = page_ref.locator(
                '[role="listbox"] [role="option"]:visible, '
                '[role="listbox"] li:visible, '
                '[role="option"]:visible, '
                '[role="menuitem"]:visible'
            )
            # The menu often renders a beat after the click. Reading it once was
            # producing false "unanswered_required_question" skips for questions
            # the bank already answered (e.g. "Are you open to relocation?").
            for _attempt in range(5):
                if opts.count() > 0:
                    break
                page_ref.wait_for_timeout(450)
                opts = page_ref.locator(
                    '[role="listbox"] [role="option"]:visible, '
                    '[role="listbox"] li:visible, '
                    '[role="option"]:visible, '
                    '[role="menuitem"]:visible'
                )
            if opts.count() == 0 and "currency" in low_aria:
                page_ref.keyboard.press("Escape")
                page_ref.wait_for_timeout(150)
                continue
            chosen = False
            ans_low = ans.strip().lower()
            for j in range(opts.count()):
                opt_el = opts.nth(j)
                opt_txt = (opt_el.inner_text() or "").strip().lower()
                if _option_matches(opt_txt, ans_low):
                    opt_el.scroll_into_view_if_needed()
                    opt_el.click(timeout=2500)
                    page_ref.wait_for_timeout(200)
                    chosen = True
                    break
            if not chosen and ans_low == "ziprecruiter":
                for j in range(opts.count()):
                    opt_el = opts.nth(j)
                    opt_txt = (opt_el.inner_text() or "").strip().lower()
                    if any(fb in opt_txt for fb in ("job board", "online", "search engine", "other", "indeed", "linkedin")):
                        opt_el.scroll_into_view_if_needed()
                        opt_el.click(timeout=2500)
                        page_ref.wait_for_timeout(200)
                        chosen = True
                        break
            opts2_count = 0
            if not chosen:
                # Many of these menus are searchable selects: the option list only
                # renders after you type. Without this, every question whose answer
                # exists but whose options need filtering is reported "unanswered".
                try:
                    typed = ans.strip()[:24]
                    page_ref.keyboard.type(typed, delay=25)
                    page_ref.wait_for_timeout(600)
                    opts2 = page_ref.locator(
                        '[role="listbox"] [role="option"]:visible, '
                        '[role="listbox"] li:visible, '
                        '[role="option"]:visible, '
                        '[role="menuitem"]:visible'
                    )
                    opts2_count = opts2.count()
                    for j in range(min(opts2.count(), 40)):
                        opt_el = opts2.nth(j)
                        opt_txt = (opt_el.inner_text() or "").strip().lower()
                        if _option_matches(opt_txt, ans_low):
                            opt_el.click(timeout=2500)
                            page_ref.wait_for_timeout(200)
                            chosen = True
                            break
                except Exception:
                    pass
            if not chosen:
                # Radix/Select triggers often commit closed-trigger typeahead directly
                # into the button text without opening a [role="listbox"] popover.
                try:
                    cur_after = (qbtn.inner_text(timeout=800) or "").strip()
                    if zr_combobox_selected(cur_after, ans_low):
                        chosen = True
                except Exception:
                    pass
            if not chosen:
                # Fallback: pick a sensible rendered option instead of abandoning the form.
                try:
                    from core.common.form_filler import _fallback_option_text
                    _opts_txt = []
                    for _j in range(min(opts.count(), 40)):
                        _t = (opts.nth(_j).inner_text() or "").strip()
                        if _t:
                            _opts_txt.append(_t)
                    if not _opts_txt:
                        _dlg = page_ref.locator('[role="dialog"] [role="option"]:visible, [role="dialog"] li:visible')
                        for _j in range(min(_dlg.count(), 40)):
                            _t = (_dlg.nth(_j).inner_text() or "").strip()
                            if _t and _t.lower() not in ("continue", "close", "submit", "cancel", "back"):
                                _opts_txt.append(_t)
                    _fb = _fallback_option_text(_opts_txt, aria, profile)
                    if _fb:
                        for _j in range(min(opts.count(), 40)):
                            if (opts.nth(_j).inner_text() or "").strip() == _fb:
                                opts.nth(_j).click(timeout=2000)
                                chosen = True
                                break
                        if not chosen:
                            _dlg = page_ref.locator('[role="dialog"] [role="option"]:visible, [role="dialog"] li:visible')
                            for _j in range(min(_dlg.count(), 40)):
                                if (_dlg.nth(_j).inner_text() or "").strip() == _fb:
                                    _dlg.nth(_j).click(timeout=2000)
                                    chosen = True
                                    break
                        if chosen:
                            page_ref.wait_for_timeout(250)
                            logger.info("[zr-fallback-combo] %r -> %r", aria[:60], _fb[:40])
                except Exception:
                    pass
            if not chosen:
                try:
                    _diag = page_ref.evaluate(r"""() => {
                      const vis = el => el && el.getClientRects().length > 0;
                      const out = {popovers: [], candidates: []};
                      for (const el of document.querySelectorAll('[role=listbox], [role=menu], [role=dialog], [class*=popover i], [class*=menu i], [class*=dropdown i], [class*=option i]')) {
                        if (vis(el)) out.popovers.push({tag: el.tagName, role: el.getAttribute('role'), cls: (el.className || '').toString().slice(0, 80), text: (el.innerText || '').replace(/\s+/g, ' ').slice(0, 300)});
                      }
                      for (const el of document.querySelectorAll('[role=option], [role=menuitem], [role=radio], li, button')) {
                        if (!vis(el)) continue;
                        const t = (el.innerText || '').trim().replace(/\s+/g, ' ');
                        if (t && t.length < 80) out.candidates.push({tag: el.tagName, role: el.getAttribute('role'), text: t});
                      }
                      return out;
                    }""")
                except Exception:
                    _diag = {}
                _zr_dbg_dump({
                    "kind": "zr_question_unanswered",
                    "at": time.strftime("%H:%M:%S"),
                    "company": company,
                    "title": job_title,
                    "aria": aria,
                    "ans": ans,
                    "opts_click": opts.count(),
                    "opts_typed": opts2_count,
                    "qbtn_html": (qbtn.evaluate("el => el.outerHTML") or "")[:1200],
                    "diag": _diag,
                })
                page_ref.keyboard.press("Escape")
                page_ref.wait_for_timeout(150)
                return False, f"unanswered_required_question: {aria}"
        except Exception:
            try:
                page_ref.keyboard.press("Escape")
            except Exception:
                pass
            return False, f"unanswered_required_question: {aria}"

    # Handle visible required/affirmation checkboxes
    checkboxes = container.locator('input[type="checkbox"]:visible')
    for idx in range(checkboxes.count()):
        if idx >= checkboxes.count():
            break
        cb = checkboxes.nth(idx)
        if cb.is_checked():
            continue
        cb_lbl = (cb.get_attribute("aria-label") or "").strip()
        if not cb_lbl:
            fid = cb.get_attribute("id") or ""
            if fid:
                lbl_el = container.locator(f'label[for="{fid}"]')
                if lbl_el.count() > 0:
                    cb_lbl = (lbl_el.first.inner_text() or "").strip()
        if not cb_lbl:
            try:
                cb_lbl = str(cb.evaluate("el => (el.closest('label, div')?.innerText || '').trim()") or "")
            except Exception:
                cb_lbl = ""
        cb_name = (cb.get_attribute("name") or "").lower()
        low = f"{cb_lbl} {cb_name}".lower()
        if "optout" in low or "opt-out" in low or "opt out" in low:
            continue
        if any(k in low for k in ("agree", "attest", "certify", "affirm", "acknowledge", "confirm", "understand", "truthful", "consent", "allow")):
            try:
                cb.check(force=True)
            except Exception:
                pass

    return True, ""


def _close_any_modal(page: Page) -> None:
    """Dismiss any open ZipRecruiter apply, upsell (Be Seen First), or exit-confirm modal."""
    for _ in range(4):
        try:
            save_exit = page.locator('button:visible:has-text("Save & Exit")').first
            if save_exit.count() > 0 and save_exit.is_visible():
                save_exit.click(timeout=3000)
                page.wait_for_timeout(300)
                continue

            skip_bsf = page.locator(
                '[data-testid="bsf-main-entrypoint-skip"]:visible, button:visible:has-text("Skip for Now")'
            ).first
            if skip_bsf.count() > 0 and skip_bsf.is_visible():
                skip_bsf.click(timeout=3000)
                page.wait_for_timeout(300)
                continue

            close_btn = page.locator(
                '[data-focus-lock-disabled="false"] button:visible[aria-label*="close" i], '
                '[role="dialog"]:visible button:visible[aria-label*="close" i], '
                '[role="dialog"]:visible button:visible:has-text("Cancel")'
            ).first
            if close_btn.count() > 0 and close_btn.is_visible():
                close_btn.click(timeout=3000)
                page.wait_for_timeout(300)
                continue

            lock = page.locator('[data-focus-lock-disabled="false"]')
            if lock.count() == 0:
                break
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
        except Exception:
            break


def _submit_opened_modal_or_verify(
    page: Page,
    job_url: str,
    job_id: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None,
    job_title: str = "",
    company: str = "",
    csv_path: str | Path = "applications.csv",
) -> dict[str, Any]:
    """Complete a multi-step 1-Click Apply modal and confirm Applied status."""
    _gate = company_guard_reason(company, csv_path, title=job_title, url=job_url)
    if _gate:
        return {"status": "skipped", "reason": _gate, "application_id": "", "url": job_url}
    from core.common.eligibility import evaluate_posting_eligibility

    if job_title:
        _pre_elig = evaluate_posting_eligibility(job_title, "", profile=profile, min_description_chars=0)
        if _pre_elig["decision"] == "ineligible":
            return {"status": "skipped", "reason": _pre_elig["reason"], "application_id": "", "url": job_url}
    submitted_clicked = False
    prev_txt = ""
    repair_attempted = False
    for _step in range(8):
        try:
            page.wait_for_function(
                """() => {
                  const bsf = document.querySelector('[data-testid="bsf-main-entrypoint-skip"]');
                  if (bsf && bsf.offsetParent !== null) return true;
                  const dlgs = Array.from(document.querySelectorAll('[role="dialog"]')).filter(d => d.offsetParent !== null);
                  return dlgs.some(d => /skip for now|send a message|submit|continue|next/i.test(d.innerText || ''));
                }""",
                timeout=2800,
            )
        except Exception:
            pass

        # Upsells and message prompts alone do not establish submission.
        if page.locator('[data-testid="bsf-main-entrypoint-skip"]:visible, button:visible:has-text("Skip for Now")').count() > 0:
            _close_any_modal(page)
            return {"status": "submission_unknown", "reason": "ziprecruiter_intermediate", "application_id": "", "url": job_url}

        modal = page.locator(
            '[role="dialog"]:visible:has-text("Applying to"), '
            '[role="dialog"]:visible:has-text("Submit"), '
            '[role="dialog"]:visible:has-text("Continue"), '
            '[role="dialog"]:visible:has-text("Next"), '
            '[data-testid*="apply-modal"]:visible'
        ).last
        if modal.count() == 0 or not modal.is_visible():
            break

        modal_txt = (modal.inner_text() or "").strip()
        lowered_txt = modal_txt.lower()
        if "send a message to this employer" in lowered_txt:
            _close_any_modal(page)
            return {"status": "submission_unknown", "reason": "ziprecruiter_intermediate", "application_id": "", "url": job_url}

        ok, skip_reason = _fill_container_questions(
            modal, answer_bank, profile, answers_path, job_title=job_title, company=company
        )
        if not ok:
            _close_any_modal(page)
            return {"status": "skipped", "reason": skip_reason, "application_id": "", "url": job_url}

        submit_btn = modal.locator(
            'button:visible:text-is("Submit"), button:visible:has-text("Submit"), button:visible:has-text("Send Application"), input[type="submit"]:visible'
        ).first
        if submit_btn.count() > 0 and submit_btn.is_visible():
            try:
                submit_btn.scroll_into_view_if_needed()
                if paused_before_submit(page):
                    return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
                submit_btn.click(timeout=4000)
                submitted_clicked = True
                page.wait_for_timeout(1300)
            except PlaywrightError as exc:
                logger.warning("ZipRecruiter submit click failed (%s)", type(exc).__name__)
                _close_any_modal(page)
                return {
                    "status": "submission_unknown",
                    "reason": "ziprecruiter_no_confirmation",
                    "application_id": "",
                    "url": job_url,
                }
            modal_err = extract_visible_validation_error(modal)
            if modal_err:
                _close_any_modal(page)
                return {
                    "status": "failed",
                    "reason": f"ziprecruiter_validation: {modal_err}",
                    "application_id": "",
                    "url": job_url,
                }
            break

        continue_btn = modal.locator(
            'button:visible:text-is("Continue"), button:visible:has-text("Continue"), button:visible:has-text("Next")'
        ).first
        if continue_btn.count() > 0 and continue_btn.is_visible():
            if modal_txt == prev_txt:
                # Required custom fields prevented modal progression. Before giving up,
                # capture what the modal actually contains and try resolving its labels:
                # a code-identifier reason names no question, which is how this stayed
                # unfixed for hundreds of skips.
                fields: list[dict[str, Any]] = []
                try:
                    fields = modal.evaluate(
                        """(m) => {
                          const vis = el => { const r = el.getBoundingClientRect();
                            return r.width > 0 && r.height > 0; };
                          const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
                          const labelFor = el => {
                            const direct = el.closest('label')?.innerText
                              || (el.id && m.querySelector(`label[for="${el.id}"]`)?.innerText)
                              || el.getAttribute('aria-label') || '';
                            if (direct && clean(direct)) return direct;
                            const lb = el.getAttribute('aria-labelledby');
                            if (lb) {
                              const t = lb.split(/\\s+/).map(id => clean(m.getElementById(id)?.innerText)).filter(Boolean).join(' ');
                              if (t) return t;
                            }
                            const fs = el.closest('fieldset');
                            if (fs && fs.querySelector('legend')) return clean(fs.querySelector('legend').innerText);
                            // The question text usually sits in the nearest block that also
                            // holds the control; historic rows skipped label-less fields as the
                            // opaque "custom_modal_fields", so walk up a few levels first.
                            let p = el.parentElement;
                            for (let depth = 0; depth < 4 && p; depth++, p = p.parentElement) {
                              const t = clean(p.innerText || p.textContent);
                              if (t && t.length <= 160) return t;
                            }
                            return el.getAttribute('placeholder') || '';
                          };
                          const out = [];
                          let idx = 0;
                          for (const el of m.querySelectorAll('input, select, textarea, [role="combobox"], button[aria-haspopup]')) {
                            if (!vis(el)) continue;
                            const lbl = labelFor(el) || '';
                            try { el.setAttribute('data-zr-repair', String(idx)); } catch (e) {}
                            out.push({
                              idx,
                              tag: el.tagName, type: el.type || el.getAttribute('role') || '',
                              name: el.name || '', id: el.id || '',
                              label: clean(lbl).slice(0, 140),
                              aria_label: (el.getAttribute('aria-label') || '').slice(0, 140),
                              role: el.getAttribute('role') || '',
                              haspopup: el.getAttribute('aria-haspopup') || '',
                              placeholder: el.getAttribute('placeholder') || '',
                              required: el.required === true || el.getAttribute('aria-required') === 'true',
                              value: (el.value || el.innerText || '').trim().slice(0, 40),
                            });
                            idx++;
                          }
                          return out;
                        }"""
                    ) or []
                except Exception:
                    fields = []
                if answers_path:
                    try:
                        dump_path = Path(answers_path).parent / "zr_modal_dump.json"
                        dump_path.parent.mkdir(parents=True, exist_ok=True)
                        with open(dump_path, "a", encoding="utf-8") as fh:
                            fh.write(json.dumps({"at": time.strftime("%H:%M:%S"), "company": company,
                                                  "title": job_title, "url": job_url, "fields": fields}) + "\n")
                    except Exception:
                        pass
                repairs, unresolved = zr_modal_repair_plan(
                    fields, answer_bank, profile, company=company, job_title=job_title
                )
                if repairs and not repair_attempted:
                    repair_attempted = True
                    applied = _zr_apply_modal_repairs(modal, fields, repairs)
                    if applied:
                        logger.info(
                            "ZipRecruiter modal repair filled %d field(s): %s",
                            applied,
                            ", ".join(lbl for _i, lbl, _a in repairs)[:120],
                        )
                        try:
                            continue_btn.scroll_into_view_if_needed()
                            continue_btn.click(timeout=4000)
                            page.wait_for_timeout(1000)
                        except Exception:
                            pass
                        continue
                _close_any_modal(page)
                return {
                    "status": "skipped",
                    "reason": zr_modal_unanswered_reason(unresolved, fields),
                    "application_id": "",
                    "url": job_url,
                }
            prev_txt = modal_txt
            try:
                continue_btn.scroll_into_view_if_needed()
                continue_btn.click(timeout=4000)
                page.wait_for_timeout(1000)
                continue
            except Exception:
                break

        break

    # Verify post-submit state before closing any confirmation modal
    apply_now = page.locator('[data-testid="apply-now-button"]').first
    btn_label = ""
    if apply_now.count() > 0:
        try:
            btn_label = f"{apply_now.inner_text() or ''} {apply_now.get_attribute('aria-label') or ''}".lower()
        except Exception:
            btn_label = ""
    if submitted_clicked and not re.match(r"^applied\b", btn_label.strip()):
        for _ in range(4):
            try:
                page.wait_for_timeout(750)
                if apply_now.count() > 0:
                    btn_label = f"{apply_now.inner_text() or ''} {apply_now.get_attribute('aria-label') or ''}".lower()
                    if re.match(r"^applied\b", btn_label.strip()):
                        break
            except Exception:
                break
    # Dismiss any remaining post-submit confirmation/upsell/exit modal
    _close_any_modal(page)
    if submitted_clicked and re.match(r"^applied\b", btn_label.strip()):
        evidence.save_submission_evidence(page, job_url, "ziprecruiter", "ziprecruiter_submitted")
        return {"status": "submitted", "reason": "", "application_id": job_id, "url": job_url}

    if not submitted_clicked:
        # Check if 1-Click Apply completed immediately without opening a dialog
        if re.match(r"^applied\b", btn_label.strip()):
            evidence.save_submission_evidence(page, job_url, "ziprecruiter", "ziprecruiter_1click_submitted")
            return {"status": "submitted", "reason": "ziprecruiter_1click_submitted", "application_id": job_id, "url": job_url}
        _close_any_modal(page)
        return {
            "status": "skipped",
            "reason": "modal_incomplete_before_submit",
            "application_id": "",
            "url": job_url,
        }

    # Submit was clicked, but neither the upsell modal, employer-message prompt, nor "Applied"
    # button state appeared. Never treat an unconfirmed click as a confirmed submission.
    return {
        "status": "submission_unknown",
        "reason": "ziprecruiter_no_confirmation",
        "application_id": "",
        "url": job_url,
    }


def apply_to_job(
    page: Page,
    job_url: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    csv_path: str | Path = "applications.csv",
) -> dict[str, Any]:
    """Open a ZipRecruiter job, check 1-Click Apply eligibility, fill questions, and submit."""
    profile = profile or {}
    try:
        page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)

        already = page.locator('button:has-text("Applied"), button:text-is("Applied"), span:text-is("Applied")').count() > 0
        if already:
            return {"status": "skipped", "reason": "already_applied", "application_id": "", "url": job_url}

        one_click_btn = page.locator(
            'button[data-testid="apply-now-button"], button:has-text("1-Click Apply"), button:has-text("Quick Apply"), button:has-text("Apply Now")'
        ).first
        if one_click_btn.count() == 0:
            return {
                "status": "skipped",
                "reason": "unavailable_offsite_ats",
                "application_id": "",
                "url": job_url,
            }

        btn_text = (one_click_btn.inner_text() or "").lower()
        if "company site" in btn_text or btn_text.strip() == "apply":
            return {
                "status": "skipped",
                "reason": "unavailable_offsite_ats",
                "application_id": "",
                "url": job_url,
            }

        if not send:
            return {
                "status": "ready",
                "reason": "dry_run",
                "application_id": "",
                "url": job_url,
            }

        one_click_btn.click()
        page.wait_for_timeout(1200)
        return _submit_opened_modal_or_verify(
            page=page,
            job_url=job_url,
            job_id=extract_job_id_from_url(job_url),
            answer_bank=answer_bank,
            profile=profile,
            answers_path=answers_path,
            csv_path=csv_path,
        )
    except Exception as exc:
        logger.error("ZipRecruiter apply failed for %s: %s", job_url, exc)
        return {"status": "failed", "reason": str(exc), "application_id": "", "url": job_url}


def apply_from_search_pages(
    page: Page,
    keywords_list: list[str],
    location: str = "United States",
    remote_only: bool = True,
    quick_apply_only: bool = True,
    max_pages: int = 20,
    answer_bank: dict[str, str] | None = None,
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    already_ids: set[str] | None = None,
    limit: int | None = None,
    target_sent: int | None = None,
    stop_check: Callable[[], bool] | None = None,
    on_result: Callable[[dict[str, Any]], None] | None = None,
    wait_fn: Callable[[], Any] | None = None,
    csv_path: str | Path = "applications.csv",
    query_cursor_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run split-pane 1-Click Apply across ZipRecruiter search pages."""
    answer_bank = answer_bank if answer_bank is not None else {}
    profile = profile or {}
    already = set(already_ids or set())
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    processed = 0
    blocked_reason = ""

    from core.common.query_rotation import QueryRotationCursor, rotate_queries

    cursor_path = query_cursor_path or str(Path(csv_path).with_name("queue_state.query_cursor.json"))
    _cursor = QueryRotationCursor(cursor_path, platform="ziprecruiter")
    _offset = _cursor.claim_next_offset(len(keywords_list))
    _ordered_queries = rotate_queries(keywords_list, _offset)
    exhausted_queries: set[str] = set()
    # Round-robin across queries: every query gets page 1 before any query gets
    # page 2, so two saturated queries can no longer starve the other six.
    for page_num in range(1, max(1, int(max_pages)) + 1):
        for kw in _ordered_queries:
            if kw in exhausted_queries:
                continue
            if target_sent is not None and counts["submitted"] >= target_sent:
                return {**counts, "blocked": blocked_reason}
            if limit is not None and processed >= limit:
                return {**counts, "blocked": blocked_reason}
            if stop_check and stop_check():
                return {**counts, "blocked": blocked_reason}

            search_url = build_search_url(
                keywords=kw,
                location=location,
                page_num=page_num,
                remote_only=remote_only,
            )
            logger.info("ZipRecruiter split-pane search [%s p.%d]: %s", kw, page_num, search_url)
            if page.is_closed():
                _replacement = new_driver_tab(page.context, old_page=page, platform="ziprecruiter",
                                              origin="ziprecruiter_replacement")
                if _replacement is None:
                    logger.warning("ZipRecruiter replacement tab refused by tab manager — stopping this pass.")
                    return {**counts, "blocked": "tab_admission_refused"}
                page = _replacement
            page_load_failed = False
            for _attempt in range(2):
                try:
                    page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                    break
                except Exception as exc:
                    msg = str(exc).lower()
                    if "closed" in msg:
                        _replacement = new_driver_tab(page.context, old_page=page, platform="ziprecruiter",
                                                      origin="ziprecruiter_replacement")
                        if _replacement is None:
                            page_load_failed = True
                            break
                        page = _replacement
                        continue
                    if "timeout" in msg and _attempt == 0:
                        page.wait_for_timeout(1500)
                        continue
                    logger.warning("ZipRecruiter search page failed (%s): %s — skipping page.", search_url, exc)
                    page_load_failed = True
                    break
            else:
                page_load_failed = True
            if page_load_failed:
                continue
            _ctx = page.context
            try:
                page.wait_for_timeout(1800)
                if is_cloudflare_challenge(page):
                    blocked_reason = "cloudflare_challenge"
                    logger.warning("Cloudflare challenge detected on %s — halting immediately.", search_url)
                    return {**counts, "blocked": blocked_reason}

                cards = page.locator("article")
                total_cards = cards.count()
            except Exception as exc:
                # The tab can die while the search settles — a closed page is not a dead
                # browser, and the previous run crashed here after exactly one submission.
                if "closed" not in str(exc).lower():
                    raise
                logger.warning("ZipRecruiter tab closed mid-search — reopening and continuing.")
                try:
                    page = new_driver_tab(_ctx, old_page=page, platform="ziprecruiter",
                                          origin="ziprecruiter_replacement")
                    if page is None:
                        return {**counts, "blocked": "tab_admission_refused"}
                except Exception:
                    return {**counts, "blocked": "browser_context_closed"}
                continue
            if total_cards == 0:
                logger.info("No cards on %s page %d; marking query exhausted for this run.", kw, page_num)
                exhausted_queries.add(kw)
                continue

            try:
                page_cards: list[dict[str, Any]] = page.evaluate(
                    """
                    () => Array.from(document.querySelectorAll('article')).map((c, idx) => {
                      const titleBtn = c.querySelector('[data-testid="job-card-activation"]');
                      const compEl = c.querySelector('[data-testid="job-card-company"], a[href*="/co/"], span[class*="company"]');
                      const text = (c.innerText || '').toLowerCase();
                      const titleLow = ((titleBtn?.innerText || '').trim()).toLowerCase();
                      const isTest = titleLow.includes('do not apply') || titleLow.includes('[test') || titleLow.startsWith('test -');
                      const isLocalOnly = titleLow.includes('local candidates only') || titleLow.includes('local to ') || titleLow.includes('onsite') || titleLow.includes('on-site') || titleLow.includes('[hybrid');
                      const cardOnsite = (text.includes('• on-site') || text.includes('· on-site')) && !text.includes('remote');
                      return {
                        idx,
                        title: (titleBtn?.innerText || '').trim(),
                        company: (compEl?.innerText || '').trim(),
                        hasOneClick: text.includes('1-click apply') || text.includes('quick apply'),
                        skipMismatch: isTest || (isLocalOnly && !titleLow.includes('remote')) || cardOnsite,
                      };
                    })
                    """
                )
            except Exception as exc:
                if "closed" not in str(exc).lower():
                    raise
                logger.warning("ZipRecruiter tab closed while reading cards — reopening.")
                try:
                    page = new_driver_tab(_ctx, old_page=page, platform="ziprecruiter",
                                          origin="ziprecruiter_replacement")
                    if page is None:
                        return {**counts, "blocked": "tab_admission_refused"}
                except Exception:
                    return {**counts, "blocked": "browser_context_closed"}
                continue

            eligible_cards = [
                c for c in page_cards
                if c.get("title")
                and (not quick_apply_only or c.get("hasOneClick"))
                and not (remote_only and c.get("skipMismatch"))
            ]
            if not eligible_cards:
                continue
            _cursor.record_progress(kw, page_num)

            for card in eligible_cards:
                if target_sent is not None and counts["submitted"] >= target_sent:
                    return {**counts, "blocked": blocked_reason}
                if limit is not None and processed >= limit:
                    return {**counts, "blocked": blocked_reason}
                if stop_check and stop_check():
                    return {**counts, "blocked": blocked_reason}

                title = str(card["title"])
                company = str(card.get("company") or "")
                dedupe_key = _job_dedupe_key(title, company)
                if dedupe_key in already:
                    continue

                _gate = company_claim(company, csv_path=csv_path, owner="ziprecruiter", title=title, job_id=dedupe_key, platform="ziprecruiter")
                if _gate:
                    already.add(dedupe_key)
                    counts["skipped"] += 1
                    processed += 1
                    if on_result:
                        on_result({
                            "job_id": dedupe_key,
                            "title": title,
                            "company": company,
                            "url": search_url,
                            "status": "skipped",
                            "reason": _gate,
                            "application_id": "",
                        })
                    continue

                idx = int(card["idx"])
                card_loc = cards.nth(idx)
                act_btn = card_loc.locator('[data-testid="job-card-activation"]').first
                if act_btn.count() == 0:
                    continue

                processed += 1
                try:
                    _close_any_modal(page)
                    act_btn.scroll_into_view_if_needed()
                    act_btn.click(timeout=4000)
                    try:
                        page.wait_for_selector('[data-testid="apply-now-button"]', timeout=2000)
                    except Exception:
                        pass
                    page.wait_for_timeout(450)
                except Exception as exc:
                    # The result list re-renders between enumeration and click, leaving
                    # nth(idx) on a stale node until the 4s timeout. Re-locate the card by
                    # its title once before counting the card as failed.
                    _recovered = False
                    if title and ("timeout" in str(exc).lower() or "waiting for locator" in str(exc).lower()):
                        try:
                            _alt = page.locator(
                                f"article:has-text({json.dumps(str(title)[:40])})"
                            ).first
                            if _alt.count() > 0:
                                _close_any_modal(page)
                                _alt.locator('[data-testid="job-card-activation"]').first.click(timeout=4000)
                                _recovered = True
                        except Exception:
                            _recovered = False
                    if not _recovered:
                        counts["failed"] += 1
                        already.add(dedupe_key)
                        if on_result:
                            on_result({
                                "job_id": dedupe_key,
                                "title": title,
                                "company": company,
                                "url": search_url,
                                "status": "failed",
                                "reason": str(exc),
                                "application_id": "",
                            })
                        continue
                    try:
                        page.wait_for_selector('[data-testid="apply-now-button"]', timeout=2000)
                    except Exception:
                        pass
                    page.wait_for_timeout(450)

                if is_cloudflare_challenge(page):
                    blocked_reason = "cloudflare_challenge"
                    return {**counts, "blocked": blocked_reason}

                current_url = page.url
                job_id = extract_job_id_from_url(current_url) or dedupe_key
                if job_id in already:
                    already.add(dedupe_key)
                    continue

                apply_btn = page.locator('[data-testid="apply-now-button"]').first
                from core.common.eligibility import evaluate_posting_eligibility

                detail = page.locator('[data-testid="job-description"], [data-testid="job-details"], [class*="jobDescription"]').first
                detail_text = ""
                try:
                    if detail.count():
                        detail_text = detail.inner_text(timeout=2000)
                except Exception:
                    detail_text = ""
                _elig = evaluate_posting_eligibility(title, detail_text, profile=profile, min_description_chars=160 if detail_text else 0)
                if _elig["decision"] == "ineligible" or (detail_text and _elig["decision"] != "eligible"):
                    res = {"status": "skipped", "reason": _elig["reason"], "application_id": "", "url": current_url}
                elif apply_btn.count() == 0:
                    res = {"status": "skipped", "reason": "unavailable_offsite_ats", "application_id": "", "url": current_url}
                else:
                    try:
                        page.wait_for_function(
                            """() => {
                              const b = document.querySelector('[data-testid="apply-now-button"]');
                              return b && b.getAttribute('aria-disabled') !== 'true' && b.getAttribute('aria-busy') !== 'true';
                            }""",
                            timeout=2500,
                        )
                    except Exception:
                        pass
                    tag_name = (apply_btn.evaluate("e => e.tagName") or "").upper()
                    btn_text = (apply_btn.inner_text() or "").strip().lower()
                    btn_aria = (apply_btn.get_attribute("aria-label") or "").strip().lower()

                    if "applied" in btn_text or "applied" in btn_aria:
                        res = {"status": "skipped", "reason": "already_applied", "application_id": "", "url": current_url}
                    elif tag_name == "A" or "opens in new tab" in btn_aria or "company site" in btn_text:
                        offsite_href = (apply_btn.get_attribute("href") or "").strip() if tag_name == "A" else ""
                        res = {
                            "status": "skipped",
                            "reason": "unavailable_offsite_ats",
                            "application_id": "",
                            "url": current_url,
                            "offsite_url": offsite_href,
                        }
                    elif not any(
                        tok in btn_text or tok in btn_aria
                        for tok in ("1-click apply", "quick apply", "continue")
                    ):
                        res = {"status": "skipped", "reason": "unavailable_offsite_ats", "application_id": "", "url": current_url}
                    elif not send:
                        res = {"status": "ready", "reason": "dry_run", "application_id": "", "url": current_url}
                    else:
                        try:
                            apply_btn.click(timeout=4000)
                            try:
                                page.wait_for_function(
                                    """() => {
                                      const ab = document.querySelector('[data-testid="apply-now-button"]');
                                      if (ab && /applied/i.test((ab.innerText||'') + ' ' + (ab.getAttribute('aria-label')||''))) return true;
                                      const bsf = document.querySelector('[data-testid="bsf-main-entrypoint-skip"]');
                                      if (bsf && bsf.offsetParent !== null) return true;
                                      const dlgs = Array.from(document.querySelectorAll('[role="dialog"]'));
                                      return dlgs.some(d => d.offsetParent !== null && /submit|continue|next|skip for now|send a message/i.test(d.innerText || ''));
                                    }""",
                                    timeout=4000,
                                )
                            except Exception:
                                pass
                            res = _submit_opened_modal_or_verify(
                                page=page,
                                job_url=current_url,
                                job_id=job_id,
                                answer_bank=answer_bank,
                                profile=profile,
                                answers_path=answers_path,
                                job_title=title,
                                company=company,
                                csv_path=csv_path,
                            )
                        except Exception as exc:
                            _close_any_modal(page)
                            res = {"status": "failed", "reason": str(exc), "application_id": "", "url": current_url}

                log_status = "dry_run" if res["status"] == "ready" else res["status"]
                counts[log_status] = counts.get(log_status, 0) + 1
                already.add(dedupe_key)
                already.add(job_id)

                if on_result:
                    on_result({
                        "job_id": job_id,
                        "title": title,
                        "company": company,
                        "url": res.get("url") or current_url,
                        "status": log_status,
                        "reason": res.get("reason", ""),
                        "application_id": res.get("application_id", ""),
                        "offsite_url": res.get("offsite_url", ""),
                    })

                if wait_fn and log_status in {"submitted", "dry_run"}:
                    wait_fn()

    return {**counts, "blocked": blocked_reason}
