"""Shared form-filling & anti-bot helper reused across ATS and job-board Playwright drivers."""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import Error as PlaywrightError, FrameLocator, Locator, Page

from core.common import guards
from core.common.answers import lookup, record_unknown
from core.common.cover_letters import generate as generate_cover_letter
from core.common.resumes import select_resume_for_job

logger = logging.getLogger(__name__)

_PROFILE_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "firstName": ("first name", "given name", "fname", "first_name"),
    "lastName": ("last name", "family name", "lname", "surname", "last_name"),
    "fullName": ("full name", "legal name", "your name", "applicant name"),
    "email": ("email", "e-mail"),
    "phone": ("phone", "mobile", "telephone", "cell", "contact number"),
    "headline": ("headline",),
    "city": ("city", "town", "locality"),
    "country": ("current country", "country of origin", "country do you reside", "country"),
    "currentCompany": ("current company", "employer", "most recent company"),
    "currentTitle": ("current title", "job title", "most recent title"),
    "linkedin": ("linkedin",),
    "github": ("github",),
    "website": ("website", "portfolio", "personal url"),
}

_SKIP_INPUT_LABELS = {"clear", "clear input", "search", "close"}


def is_visible_captcha(page: Page) -> bool:
    """Return True only when a visible interactive Cloudflare/Turnstile/hCaptcha/reCAPTCHA gate blocks the page."""
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    if any(m in title for m in ("just a moment", "verify you are human", "checking your browser")):
        return True
    try:
        vis_txt = (
            page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText.slice(0, 2500) : ''")
            or ""
        ).lower()
    except Exception:
        vis_txt = ""
    if any(m in vis_txt for m in ("verify you are human", "additional verification required", "unusual traffic from your computer")):
        return True
    try:
        vis_frames = page.locator(
            'iframe[src*="challenges.cloudflare.com"]:visible, '
            'iframe[src*="hcaptcha.com/captcha"]:visible, '
            'iframe[src*="recaptcha"][src*="bframe"]:visible, '
            '[class*="cf-turnstile"]:visible'
        ).count()
        if vis_frames > 0:
            return True
    except Exception:
        pass
    return False


def is_expired_posting(page: Page) -> bool:
    """True when the ATS answers with a closed/removed posting page.

    These were being logged as `no_submit_button` (indistinguishable from a real
    driver bug) and, after the retry policy change, re-attempted on later runs.
    Detecting the closed-posting wording marks them `expired_posting` so the queue
    drops them instead of retrying dead links.
    """
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        txt = (page.locator("body").first.inner_text(timeout=2000) or "")[:2000].lower()
    except Exception:
        txt = ""
    if not txt:
        return False
    if ("404" in title or "not found" in title) and any(k in txt for k in ("job", "position", "posting", "page")):
        return True
    return any(
        k in txt
        for k in (
            "job you are looking for is no longer open",
            "might have closed, or it has been removed",
            "job posting you're looking for might have closed",
            "job you requested was not found",
            "this job posting is no longer active",
            "this job posting is no longer accepting",
            "no longer accepting applications",
            "this job has been closed",
            "this job is no longer available",
            "this job posting has been closed",
            "this posting is no longer available",
            "sorry, this job was removed",
            "position has been filled",
        )
    )


def _clean_phone(value: Any) -> str:
    """Reduce any phone value to one dialable number.

    Live screenshots showed a SmartApply phone input holding
    "<number A>, <number B>, <number C>" with a +1 country selector — a list where
    a single number belongs. Employers see that as a broken application, so every phone
    fill now passes through here: first segment only, digits/+ preserved, nothing else.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    first = text.split(",")[0].split(";")[0].split("/")[0].strip()
    cleaned = re.sub(r"[^\d+]", "", first)
    if cleaned.count("+") > 1:
        cleaned = "+" + cleaned.replace("+", "")
    return cleaned


def safe_fill_text(field: Locator, value: str, page: Page) -> bool:
    """Fill a text field and verify the browser kept exactly that value.

    Chrome's saved-address autofill populates autocomplete="given-name" inputs the
    moment they receive focus, so a plain fill("Kazi") on a Greenhouse board landed
    as "KAZIKazi" and the submission failed server-side validation ("First Name*").
    Focus, wait for any autofill to land, clear, fill, then read the value back and
    fall back to real keystrokes if the check fails.
    """
    target = str(value)
    if not target:
        return True
    want = target.strip()
    for _attempt in range(3):
        try:
            field.scroll_into_view_if_needed(timeout=1500)
        except Exception:
            pass
        try:
            field.click(timeout=1500)
        except Exception:
            pass
        page.wait_for_timeout(120)
        try:
            field.fill("", timeout=2000)
        except Exception:
            pass
        page.wait_for_timeout(60)
        try:
            field.fill(target, timeout=2000)
        except Exception:
            try:
                field.press_sequentially(target, delay=8)
            except Exception:
                pass
        page.wait_for_timeout(90)
        try:
            if (field.input_value(timeout=1500) or "").strip() == want:
                return True
        except Exception:
            return False
        try:
            field.click(timeout=1500)
            field.press("Meta+a" if sys.platform == "darwin" else "Control+a")
            field.press("Backspace")
            field.press_sequentially(target, delay=8)
            page.wait_for_timeout(90)
            if (field.input_value(timeout=1500) or "").strip() == want:
                return True
        except Exception:
            pass
    return False


def match_profile_value(label_text: str, profile: dict[str, Any]) -> str | None:
    """Match a field label/name against known candidate profile fields."""
    low = (label_text or "").lower()
    for key, keywords in _PROFILE_FIELD_MAP.items():
        if any(kw in low for kw in keywords):
            val = str(profile.get(key) or "").strip()
            if val:
                return _clean_phone(val) if key == "phone" else val
    return None


def dismiss_cookie_banner(page: Page) -> None:
    """Close cookie-consent overlays that intercept ATS form Submit clicks.

    The previous version only matched OneTrust's specific ids. A generic
    `div[role="dialog"][data-ui="cookie-consent"]` therefore survived and every click
    on the page was intercepted — the ATS run reported one job failure per attempt and
    produced nothing. The shared helper covers both shapes.
    """
    try:
        from core.common.overlays import dismiss_cookie_consent
        dismiss_cookie_consent(page)
    except Exception:
        pass


def essay_fallback(
    label_text: str,
    company: str = "",
    job_title: str = "",
    profile: dict[str, Any] | None = None,
) -> str | None:
    """Return a concise tailored AI engineering summary for open-ended screening prompts."""
    low = (label_text or "").lower().strip()
    if low.startswith("why ") or any(
        k in low
        for k in (
            "describe",
            "why are you interested",
            "why are you applying",
            "why do you want",
            "why are you looking",
            "what interests you",
            "what interested you",
            "what excites you",
            "what inspired",
            "what aspects",
            "why would you like to work",
            "good candidate",
            "good fit",
            "strong fit",
            "makes you a",
            "explain your experience",
            "closely match",
            "skills, talents",
            "tell us about",
            "tell us",
            "most technically complex",
            "most impactful",
            "toolkits",
            "what tools",
            "key highlights",
            "academic/industry career",
            "explain why",
            "strong match",
            "specific role feels",
            "complex technical problem",
            "ai tools to help",
            "how do you utilize ai",
            "coding agents",
            "proven track record",
            "share one agent",
            "what attracted you",
            "anything else",
            "additional information",
            "additional comments",
            "cover letter",
            "summarise",
            "summarize",
            "what experience do you bring",
            "what experience do you have",
            "your experience with",
            "elaborate on your experience",
            "most recent ai project",
            "most recent project",
            "what initially sparked",
            "sparked your interest",
            "align with",
            "aligns with",
            "background or future goals",
            "which ai coding tools",
            "coding tools do you",
            "how do you validate",
            "how would you contribute",
            "rag-based applications",
            "backend languages and frameworks",
            "influence your decision to apply",
            "what types of agents",
            "dream project",
            "hardest thing",
            "most challenging",
            "challenging technical",
        )
    ):
        prof = profile or {}
        return generate_cover_letter(company=company or "", role=job_title or "", profile=prof)
    return None


def _resolve_field_answer(
    label_text: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    company: str = "",
    job_title: str = "",
) -> str | None:
    """Resolve standardized policy/EEO/profile/answer_bank/essay responses for a field label."""
    if guards.detect_question_trap(label_text)["is_trap"]:
        return None
    low = (label_text or "").lower()
    # Custom ATS forms append UI hints to labels ("Location * (required)"); strip
    # them so every keyword rule below sees the same question text.
    low = re.sub(r"\s*\((?:required|optional)\)", "", low).strip()
    # Strip trailing asterisks / unicode required markers / "*\nRequired" hints so
    # exact-label rules ("Address", "Overall years of experience") still see the question.
    _label_clean = re.sub(r"[\s*✱:]+$", "", low.replace("✱", "*"))
    _label_clean = re.sub(r"\s*\n?\s*required\s*$", "", _label_clean).strip(" *:✱\n\t")
    # Protected question families (self-ID, work authorization, salary, consent,
    # legal declarations, export control) may only be answered by an explicit
    # curated entry or a deterministic policy rule — never a fuzzy bank match or
    # generated prose. See core/common/guards.py.
    _guard_category = guards.classify_question(label_text)
    _is_legacy_owner = _is_legacy_owner_profile(profile)
    _country = str(profile.get("country") or "").strip()
    _country_low = _country.lower()
    _is_us = _country_low in {"united states", "united states of america", "usa", "us", "u.s."}
    _is_india = _country_low in {"india", "in"}
    _city = str(profile.get("city") or "").strip()
    if not _city and _is_legacy_owner and _is_india:
        _city = "Pune"
    _state = str(profile.get("state") or profile.get("region") or ("Maharashtra" if _is_india and _is_legacy_owner else "")).strip()
    _location_full = ", ".join(p for p in (_city, _state, _country) if p)
    _requires_sponsorship = profile.get("requiresSponsorship")
    if _requires_sponsorship is None and _is_legacy_owner:
        _requires_sponsorship = not _is_us if _country else True
    _authorized_countries = {
        str(c).strip().lower() for c in (profile.get("authorizedCountries") or []) if str(c).strip()
    }
    if _country_low:
        _authorized_countries.add(_country_low)
    _work_auth_in_role = bool(_is_us) if _is_us else False
    if "opt out of ai" in low:
        return "No"
    if any(k in low for k in ("prefer to receive updates", "preferred method of contact", "receive updates about your application")):
        return "Email"
    if any(k in low for k in ("opt-in to receive email notifications", "refer.io terms", "text consent", "receiving text messages", "recruiting sms", "sms consent", "sms messages")):
        return "No"
    # Third-party application facilitators ask consent to collect/submit the application
    # on the candidate's behalf; consistent with the curated data-consent policy (Yes).
    if "on time hire" in low and "consent" in low:
        return "Yes"
    # Long informational acknowledgement checkboxes (identity-verification notices)
    # use the same acceptance policy as other attestations.
    if "identity verification" in low and ("acknowledge" in low or "by applying" in low):
        return "Yes"
    if any(
        k in low
        for k in (
            "privacy policy",
            "privacy notice",
            "recruitment privacy",
            "terms of service",
            "applicant’s statement",
            "applicant's statement",
            "i declare that all statements",
            "verify that i meet the minimum",
            "consent to the use of ai",
            "automated employment decision tools",
            "communication policy",
            "ai policy",
            "brighthire",
            "i certify that all information",
            "true and complete",
            "true, complete",
            "reflects my own experience",
            "trust is one of",
            "give my consent to these statements",
            "arbitration",
            "agreement to arbitrate",
            "privacy acknowledgement",
            "privacy acknowledgment",
            "privacy statement",
            "candidate privacy",
            "applicant privacy acknowledgement",
            "applicant privacy acknowledgment",
            "data protection notice",
            "datenschutzerklärung",
            "datenschutzerklarung",
            "datenschutz",
            "einverständnis",
            "please double-check all the information",
            "ensuring accuracy is crucial",
        )
    ):
        return "Yes"
    # A question naming the candidate's current employer ("Have you ever been employed by
    # Cognizant Technology Solutions?") must be Yes before the blanket employment-history No.
    _early_co = str(profile.get("currentCompany") or "").strip().lower()
    if _early_co and re.search(r"\b(?:employed by|worked (?:at|for)|employee (?:of|at)|engage(?:d)? with)\b", low):
        _early_first = _early_co.split()[0]
        if _early_co in low or (len(_early_first) >= 4 and _early_first in low):
            return "Yes"
    if any(
        k in low
        for k in (
            "form cc-305",
            "disability",
            "veteran",
            "vevraa",
            "hispanic",
            "interviewed at",
            "close personal relationship",
            "outside employment or activity",
            "related to anyone",
            "related to any",
            "friends or relatives",
            "know anyone who works",
            "related employee",
            "employee of a government",
            "currently employed or contracted",
            "previously been employed or contracted",
            "previously hold a position",
            "ever been employed",
            "transgender",
            "non-compete",
            "non compete",
            "non-solicitation",
            "non solicitation",
            "employment agreement",
            "receiving text messages",
            "recruiting related text messages",
            "consent to receive text",
            "receive text messages",
            "affiliated with",
            "procurement or contract award",
        )
    ):
        return "No"
    if ("not located in the united states" in low or "based outside of the united states" in low) and _country and not _is_us:
        return "I am not located in the United States"
    # Some U.S. state pickers name the escape option in the label itself ("Select
    # 'Not in the US' if you reside outside the United States"). Answering that option
    # verbatim is the only truthful choice for a non-US candidate — the generic
    # "Outside US (<country>)" string below matches no option and leaves a required
    # field empty (202 MK-0002 skips on 2026-12-29 were dominated by this shape).
    if not _is_us and _country and re.search(r"not in the (?:us|u\.s\.|usa|united states)", low):
        return "Not in the US"
    # U.S. state pickers list only US states; outside-US candidates use their country label.
    if (
        "u.s state" in low
        or "us state" in low
        or "u.s. state" in low
        or "state or canadian province" in low
        or "select the state" in low
        or "state in which you currently reside" in low
        or "state where you currently reside" in low
        or "state do you currently reside" in low
        or "state do you live in" in low
        or "state in which you live" in low
        or "state of residence" in low
        or "residing state" in low
        or "province of residence" in low
        or "select a state" in low
        or "location (state)" in low
        or bool(re.search(r"(?:^|\n)\s*state(?:\s*/\s*province)?\s*\*?$", low))
    ):
        if _is_us:
            return _state or None
        if _country:
            return f"Outside US ({_country})"
        return None
    if _is_legacy_owner and (
        "restricted from communicating with, lobbying, or working on contracts" in low
        or "close relative of a government official" in low
        or ("outside employment" in low and "conflict of interest" in low)
        or ("debarred" in low and "suspended" in low and "declared ineligible" in low)
    ):
        return "No"
    if _is_legacy_owner and "languages you are proficient in" in low:
        return "English"
    if _is_legacy_owner and "azure" in low and ("gcp" in low or "aws" in low) and "years" in low and "experience" in low:
        return "2"
    if _is_legacy_owner and "which cloud" in low and "ai" in low and "platform" in low:
        return "Azure, OpenAI API, Anthropic Claude, Gemini"
    # TS/SCI eligibility requires U.S. citizenship; the candidate holds no clearance.
    if any(k in low for k in ("sci access", "ts/sci", "sci eligible", "eligible for sci")):
        return "No"
    # Deterministic Yes/No screening questions: resolve before the fuzzy bank lookup, which
    # otherwise matches loose keys ("Who referred you?" -> "N/A", school entries) and yields
    # answers of the wrong kind for required Yes/No widgets.
    if any(
        k in low
        for k in (
            "reasonable adjustment",
            "reasonable accommodation",
            "require reasonable",
            "accommodations or adjustments",
            "adjustments or accommodations",
            "accommodation or adjustment",
        )
    ):
        return "No"
    if re.search(
        r"have you (?:ever |previously )?(?:worked|been employed|been a contractor) (?:for|at|by)\b"
        r"|have you (?:previously )?(?:been employed by|engaged with)\b"
        r"|have you (?:ever )?been (?:an? )?[\w&|.,'’\- ]{1,60}\bemployee\b",
        low,
    ):
        cur_co = str(profile.get("currentCompany") or "").strip().lower()
        first_tok = cur_co.split()[0] if cur_co else ""
        matched = bool(cur_co) and (cur_co in low or (len(first_tok) >= 4 and first_tok in low))
        return "Yes" if matched else "No"
    if any(k in low for k in ("referred by", "were you referred", "referred to this role", "referred to this position", "referred to this job", "did anyone refer", "did a current")) and "referral" not in low.replace("referrals", ""):
        return "No"
    if "high school diploma" in low or "hs diploma" in low or "high school equivalency" in low:
        return "Yes" if str(profile.get("degree") or "").strip() else None
    # Willingness questions: affirmative default for the owner (legacy) only when the
    # profile has no explicit opt-out; managed candidates need an explicit profile value.
    if "overtime" in low and any(k in low for k in ("will you work", "able to work", "willing to work", "can you work")):
        _ot = profile.get("willingOvertime")
        if _ot is None:
            return "Yes" if _is_legacy_owner else None
        return "Yes" if _ot else "No"
    if "references" in low and ("contact information" in low or "provide" in low) and any(
        k in low for k in ("comfortable", "willing", "able to", "can you provide")
    ):
        _ref = profile.get("referencesAvailable")
        if _ref is None:
            return "Yes" if _is_legacy_owner else None
        return "Yes" if _ref else "No"
    if re.search(r"\bu\.?\s?s\.?\s*persons?\b", low) and "citizen" not in low:
        return "No" if not _is_us else None
    if "can you work this schedule" in low or (
        "evenings" in low
        and "saturdays" in low
        and any(k in low for k in ("can you work", "able to work", "willing to work"))
    ):
        return "Yes" if _is_legacy_owner else None
    # Answer bank takes precedence over broad heuristics so that explicit,
    # curated answers (e.g. "Do you reside in Poland?" -> "No") are honored
    # instead of being hijacked by generic location/proficiency rules.
    bank_hit = (
        guards.exact_bank_lookup(label_text, answer_bank)
        if _guard_category
        else lookup(label_text, answer_bank, profile=profile)
    )
    if bank_hit is not None:
        return bank_hit
    # ---- Deterministic screening rules -------------------------------------
    # Grown by the answer-gap loop (scripts/ops/answer_loop.py). Every rule below is a
    # truthful fact about this candidate's profile: based in India, needs visa
    # sponsorship, no security clearance, ~3 years of experience, not a US local.
    years_raw = str(profile.get("yearsOfExperience") or "").strip()
    try:
        years_have = float(years_raw) if years_raw else 0.0
    except ValueError:
        years_have = 0.0
    _skill_target = guards.extract_skill_target(label_text)
    m_threshold = re.search(
        r"\b(?:do you have|have you got|do you possess|possess)\b.*?(\d+)\s*\+?\s*(?:or more\s+)?(?:years?|yrs?)\b", low
    )
    if m_threshold and years_have > 0 and _skill_target is None:
        return "Yes" if years_have >= float(m_threshold.group(1)) else "No"
    if re.search(r"\b(how many years|number of years|total years|overall years)\b.*\bexperience\b", low) and _skill_target is None:
        return years_raw or ("3" if _is_legacy_owner else None)
    if any(k in low for k in ("local to", "are you local", "local candidate", "reside within", "live within", "commute to the location")):
        if _country_low and _country_low not in low and (not _city or _city.lower() not in low):
            return "No"
    if "insurance industry" in low and _is_legacy_owner:
        return "No"
    if ("mile radius" in low or re.search(r"within (?:a )?\d+\s*miles?\b", low)):
        if _country_low and _country_low not in low and (not _city or _city.lower() not in low):
            return "No"
    if re.search(r"\bopt\b", low) and re.search(r"\bcpt\b", low):
        if _requires_sponsorship is True or (_is_legacy_owner and not _is_us):
            return "No"
    if "tax residence" in low or "tax resident" in low:
        return _country or None
    if "permanent residence" in low:
        if _country_low:
            return "Yes" if _country_low in low else "No"
        return None
    if "publicly available projects" in low or "git repository" in low or "github" in low and "link" in low:
        return str(profile.get("github") or "") or None
    if any(k in low for k in ("convicted of a crime", "pled no contest", "criminal record", "been convicted")):
        return "No" if _is_legacy_owner or profile.get("noCriminalRecord") else None
    if "export control" in low and any(k in low for k in ("understand", "conform", "eligible for any required")):
        return "Yes"
    # OFAC / sanctioned-country citizenship questions: the candidate is a citizen/resident
    # of their profile country, so the truthful answer is No when that country is not listed.
    _sanctioned = ("cuba", "crimea", "iran", "north korea", "russia", "syria", "sudan", "belarus", "donetsk")
    if (
        any(k in low for k in ("ofac", "following countries", "export control"))
        and re.search(r"\b(citizen|permanent resident)\b", low)
        and any(c in low for c in _sanctioned)
    ):
        if _country_low:
            return "No" if _country_low not in _sanctioned else None
        return None
    # "Are you a resident of any of these countries?" (sanctioned-country lists shown as a
    # checkbox group): the candidate's country is not on those lists, never echo "India".
    if re.search(r"\b(?:resident of any (?:of )?(?:these|the following) countries|are you a resident of any)\b", low):
        if _country_low:
            return "No" if _country_low not in _sanctioned else None
        return None
    if re.search(r"\b(?:located in one of|residency in one of|resident in one of|reside in one of)\b", low) and any(c in low for c in _sanctioned):
        if _country_low:
            return "No" if _country_low not in _sanctioned else None
        return None
    _salary_exact = {
        "salary expected",
        "salary or wage desired",
        "salary desired",
        "expected salary",
        "desired salary",
        "salary expectation",
        "target salary",
    }
    _salary_ask = _label_clean in _salary_exact or any(
        k in low
        for k in (
            "expected salary",
            "expected monthly salary",
            "monthly salary",
            "monthly compensation",
            "expected total compensation",
            "expected compensation",
            "expected pay",
            "salary expectation",
            "salary requirement",
            "salary range",
            "desired salary",
            "desired compensation",
            "desired pay",
            "target salary",
            "target compensation",
            "total comp expectations",
            "total comp",
            "total compensation expectations",
            "total package",
            "compensation expectations",
            "compensation are you targeting",
            "compensation you are targeting",
            "compensation target",
            "comp expectations",
            "pay expectations",
        )
    )
    if _salary_ask and not any(
        k in low
        for k in (
            "in your own words",
            "describe",
            "explain",
            "cover letter",
            "current salary",
            "current pay",
            "current compensation",
            "align with",
            "aligns with",
            "does the base salary",
        )
    ):
        if any(k in low for k in ("monthly", "per month", "month in usd")):
            return "3000" if _is_legacy_owner else (str(profile.get("expectedMonthlySalary") or "").strip() or None)
        sal = answer_bank.get("What is your expected salary?") or answer_bank.get("Desired Salary") or str(profile.get("expectedSalary") or "").strip()
        if sal:
            return sal
        return "$120,000 USD" if _is_legacy_owner else None
    # Willingness to work on a contractor basis mirrors the curated B2B contractor
    # answer when the operator has supplied one.
    if (
        re.search(r"(?:independent\s+)?contractor\b.{0,30}\bbasis\b", low)
        and any(k in low for k in ("willing to", "comfortable", "open to", "able to"))
    ):
        contract_ans = answer_bank.get("Are you comfortable working on a B2B contractor basis?")
        if contract_ans:
            return contract_ans
        return None
    if "drug test" in low and ("willing" in low or "submit" in low):
        return "Yes" if _is_legacy_owner or profile.get("willingDrugTest") else None
    if "fluently" in low and "english" in low and _is_legacy_owner:
        others = [w for w in ("korean", "spanish", "french", "german", "mandarin", "chinese", "japanese", "arabic", "portuguese", "russian") if w in low]
        if others:
            return "No"
    if any(k in low for k in ("mandarin", "cantonese", "japanese", "korean")) and any(k in low for k in ("proficiency", "proficient", "fluent", "fluency", "native-level", "jlpt", "speak", "spoken", "written", "conversation")) and _is_legacy_owner:
        return "No"
    if "hold any other offers" in low and _is_legacy_owner:
        return "No"
    if ("working experience with aws" in low or "major public clouds" in low) and _is_legacy_owner:
        return "Yes"
    if "location do you intend to work" in low and _country:
        return _location_full or _country
    if "practicing catholic" in low and _is_legacy_owner:
        return "No"
    if "polygraph" in low and _is_legacy_owner:
        return "N/A"
    if ("multi-gpu" in low or "8+ gpu" in low or "8+ gpus" in low) and _is_legacy_owner:
        return "No"
    if "source of your right to work" in low:
        if _requires_sponsorship is True:
            return "Require Visa Sponsorship"
        if _is_us and _requires_sponsorship is False:
            return "US Work Authorization"
        return None
    if "live near" in low and _country_low and _country_low not in low:
        return "No"
    if any(k in low for k in ("at least eighteen", "at least 18", "18 years of age", "18 or older")):
        return "Yes" if (_is_legacy_owner or profile.get("over18") is not False) else None
    if low.strip(" *:") == "export compliance":
        return "Yes"
    if "meet the attendance requirement" in low and _is_legacy_owner:
        return "Yes"
    if "are you based and plan to work from" in low and _country_low:
        return "Yes" if _country_low in low else "No"
    if "backend languages and frameworks" in low:
        stack_ans = str(profile.get("stack") or "").strip()
        return stack_ans or ("Python (FastAPI, Django), Node.js/Express, TypeScript, Java/Spring Boot; PostgreSQL and Redis in production" if _is_legacy_owner else None)
    if "employers can find you" in low or "profile can appear in employer searches" in low:
        return "Yes"
    if re.match(r"^race\b", low) and ("identify" in low or "select one option" in low or low.strip(" *:") == "race"):
        val = str(profile.get("race") or "").strip()
        return val or ("Asian" if _is_legacy_owner else None)
    if _label_clean in {"years of work experience", "years of experience", "years experience", "work experience", "total years of experience", "overall years of experience"} or low.startswith("years of work experience"):
        return years_raw or ("3" if _is_legacy_owner else None)
    if "which programming language" in low and _is_legacy_owner:
        return "Python"
    if ("served in the military" in low or "military service" in low) and _is_legacy_owner:
        return "No"
    if "relatives or household members" in low and "working" in low:
        return "No"
    if "how soon can you join" in low or _label_clean in {"available date", "date available", "availability date", "available from"} or any(k in low for k in ("available to onboard", "available to start", "earliest start date", "preferred start date", "when can you start", "when could you start")):
        avail = str(profile.get("noticePeriod") or profile.get("availability") or "").strip()
        return avail or ("Immediately" if _is_legacy_owner else None)
    if "which cloud platform" in low and any(k in low for k in ("aws", "azure", "gcp")) and _is_legacy_owner:
        return "Azure"
    if low.startswith("if you answered") and "please list" in low:
        return "N/A"
    if low.startswith("if yes") and any(k in low for k in ("charged with", "conviction", "penalty imposed")):
        return "N/A"
    if "clearance" in low:
        if "obtain" in low:
            return "Yes" if (_is_legacy_owner or _is_us) else None
        return str(profile.get("clearance") or "") or ("No" if _is_legacy_owner else None)
    if "visa status" in low:
        if _requires_sponsorship is True:
            return "Require Visa Sponsorship"
        return str(profile.get("visaStatus") or "") or None
    if "actively looking" in low or "actively interviewing" in low:
        return "Yes"
    if "lm studio" in low and _is_legacy_owner:
        return "No"
    if "sms" in low and "whatsapp" in low:
        return "No"
    if _is_india and re.search(r"\d{1,2}(?::\d{2})?\s*(?:am|pm)\s*[-–—]|to\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)", low) and re.search(r"\b(pst|pdt|est|edt|cst|cdt|mst|mdt)\b", low):
        return "No"
    # Residence-scoped authorization: true when the candidate lives in and holds work rights there.
    if any(t in low for t in ("authorized to work", "authorised to work", "legally authorized",
                              "legally authorised", "eligible to work", "right to work")) and any(
        k in low for k in ("country you reside", "country in which you reside", "country of residence",
                           "country you currently reside", "where you reside", "where you currently reside",
                           "where you live", "country where you live")
    ):
        return "Yes" if _country_low else None
    if ("authorized to work" in low or "legal right to live and work" in low or "legally authorized" in low
         or "legally entitled" in low or "eligible to work" in low or "legally permitted to work" in low):
        if _country_low and _country_low in low:
            return "Yes"
        if any(c in low for c in _authorized_countries):
            return "Yes"
        if any(tok in low for tok in ("united states", "u.s.", " u s ")) and _is_us:
            return "Yes" if _requires_sponsorship is False or profile.get("usAuthorized") else "No"
        if _requires_sponsorship is True:
            return "No"
        if _is_legacy_owner and "india" not in low:
            return "No"
        return None
    if "preferred name" in low:
        return str(profile.get("firstName") or profile.get("fullName") or "") or None
    if re.search(r"currently (?:an )?employee (?:at|of|for)\b", low) or re.search(
        r"\bdo you (?:currently|now) work (?:at|for|with)\b", low
    ):
        cur_co = str(profile.get("currentCompany") or ("Independent AI" if _is_legacy_owner else "")).strip().lower()
        return "Yes" if cur_co and cur_co in low else "No"
    if any(k in low for k in ("previously worked at", "previously worked for", "worked at or consulted for", "previously consulted for")) or ("ever worked for" in low and "subsidiar" in low):
        return "No"
    if any(k in low for k in ("east coast of the united states", "fluent in either german", "deutsche arbeitserlaubnis", "german work permit", "dutch")) and "?" in (label_text or ""):
        return "No"
    if "massachusetts notification" in low:
        return "Yes"
    if ("country" in low and any(p in low for p in ("reside", "located", "live", "based in")) and not any(x in low for x in ("authorized", "authorised", "citizen", "sponsor", "rights"))):
        return _country or None
    if _is_legacy_owner:
        if "owned back-end" in low or "api or platform products" in low or "pre-sales solutions engineer" in low or "deployed and supported an ai" in low:
            return "Yes"
        if "available start date" in low:
            return "Immediately"
        if "built ai agents" in low:
            return "Yes — I build multi-agent workflows and RAG systems in production using Python, FastAPI, LangGraph, OpenAI Agents SDK, CrewAI, and MCP at Independent AI & Digital Solutions."
        if "troubleshooting technical issues" in low:
            return "Over 3 years troubleshooting production enterprise and AI systems at Wipro Technologies (Citibank ICG & HSBC) and Independent AI & Digital Solutions using Python, FastAPI, SQL logs, and REST API diagnostics."
        if "one failure you encountered when deploying an llm" in low:
            return "In an agentic RAG workflow, malformed tool-call JSON and context drift caused retries; I added strict Pydantic schema validation, grounded citation checks, and regression evals to stabilize latency and accuracy."
    if any(k in low for k in ("most recently worked", "most recent employer", "most recent company", "last company worked")):
        cur_co = str(profile.get("currentCompany") or profile.get("previousCompany") or "").strip()
        return cur_co or None
    if "show us how you build" in low or ("paste a public link" in low and ("repo" in low or "github" in low)):
        return str(profile.get("github") or "") or None
    if any(k in low for k in ("need a visa", "need a work permit", "require a work permit", "need visa sponsorship", "will you need sponsorship")):
        if _requires_sponsorship is True:
            return "Yes"
        if _requires_sponsorship is False:
            return "No"
        return None
    if "gpa" in low:
        return str(profile.get("cgpa") or profile.get("gpa") or "") or None
    if "preferred location" in low or "preferred work location" in low or "preferred office location" in low:
        return str(profile.get("preferredLocation") or profile.get("city") or ("Remote" if _is_legacy_owner else "")) or None
    # On-site / hybrid availability: non-local remote candidates cannot commute onsite abroad.
    _office = ("office", "on-site", "onsite", "in-office", "in person", "in-person", "hybrid", "days a week", "days per week", "days/week", "commute")
    _ability = ("able to", "able commit", "open to", "can you", "willing to", "able to easily", "meet the", "are you ok", "are you okay", "comfortably", "comfortable", "would this work", "does that work", "would that work", "work for you")
    if any(k in low for k in _office) and any(k in low for k in _ability) and "remote" not in low:
        if _is_legacy_owner and _is_india:
            return "No"
        # Non-owner candidates fall through to the preference-based onsite/hybrid rule below.
    if "sexual orientation" in low:
        val = str(profile.get("sexualOrientation") or "").strip()
        return val or ("Heterosexual" if _is_legacy_owner else None)
    if "attestation" in low:
        return "Yes"
    if "notice" in low and ("provide" in low or "period" in low):
        notice = str(profile.get("noticePeriod") or "").strip()
        return notice or ("Immediate" if _is_legacy_owner else None)
    if "languages" in low and "fluent" in low:
        langs = profile.get("languages")
        if isinstance(langs, list) and langs:
            return ", ".join(str(x) for x in langs)
        return "English" if _is_legacy_owner else None
    if "programming languages" in low or "used in the last" in low:
        if _is_legacy_owner and not profile.get("skills"):
            return "Python"
        skills = profile.get("skills")
        if isinstance(skills, list) and skills:
            return str(skills[0])
        return None
    if "last ship production code" in low or "ship production code" in low:
        return "Currently shipping production AI and full-stack code daily (2025-2026)" if _is_legacy_owner else None
    if low.rstrip(" *:") in {"degree", "degree level", "highest degree", "education level", "level of education", "highest level of education completed"} or (
        "degree" in low and "discipline" not in low and "field of study" not in low and "doctoral" not in low and "phd" not in low
    ):
        deg = str(profile.get("degree") or "").strip()
        deg_low = deg.lower()
        if deg and any(t in deg_low for t in ("bachelor", "b.tech", "b.e.", "b.s.", "bsc", "undergraduate")):
            return "Bachelors Degree"
        if deg and any(t in deg_low for t in ("master", "m.tech", "m.s.", "msc", "graduate")):
            return "Masters Degree"
        return deg or ("Bachelors Degree" if _is_legacy_owner else None)
    if any(k in low for k in ("discipline", "field of study", "major")) and "minor" not in low:
        maj = str(profile.get("major") or profile.get("discipline") or "").strip()
        return maj or ("Computer Science and Engineering" if (_is_legacy_owner or "computer science" in str(profile.get("degree") or "").lower()) else None)
    if any(k in low for k in ("graduation year", "year graduated", "end date year", "end year", "year of graduation")):
        return str(profile.get("graduationYear") or "") or None
    if "graduation date" in low and "year" not in low and "month" not in low:
        edu = (profile.get("education") or [{}])[0] if isinstance(profile.get("education"), list) and profile.get("education") else {}
        yr = str(profile.get("graduationYear") or edu.get("graduationYear") or "").strip()
        end_d = str(edu.get("endDate") or "").strip()
        return end_d or (f"August {yr}" if yr else None)
    if any(k in low for k in ("which university", "last attend", "university name", "college name", "institution name", "school name")):
        edu = (profile.get("education") or [{}])[0] if isinstance(profile.get("education"), list) and profile.get("education") else {}
        return str(profile.get("college") or edu.get("school") or "").strip() or None
    if "month" in low and any(k in low for k in ("start date", "end date", "start month", "end month", "graduation month")):
        # Month selects on application forms only accept month names. A month that is not
        # recorded in the candidate's profile/answers must never be invented (enforced for
        # non-owner candidates); the legacy owner profile keeps its deterministic defaults.
        bank_month = answer_bank.get("Start date month" if "end" not in low else "End date month")
        if bank_month:
            return bank_month
        if not _is_legacy_owner:
            return None
        return "December" if ("end" in low or "graduation" in low) else "January"
    if "state/province" in low or "state of residence" in low or "which state" in low:
        if _state and _country:
            return f"{_state}, {_country}"
        return _state or (_country if _country and not _is_us else None)
    if low.rstrip(" *:") in {"location", "city", "location city", "current location"}:
        # A city field must never be answered with just the country ("India"): when the
        # profile has no city, leave it unanswered so the field is skipped, not mis-filled.
        if "city" in low:
            return _city or None
        return (_location_full if _city else None) or None
    if any(k in low for k in ("currently live", "currently located", "city of residence", "current residence")):
        return (_location_full if _city else None) or None
    if "cities are you available to work" in low or "available to work in" in low or "what cities" in low:
        return _city or None
    if "working location" in low or "relocate to" in low:
        return "Remote (Open to Relocation)" if _is_legacy_owner else None
    if any(k in low for k in ("what is your address", "mailing address", "home address", "street address", "street addres")) or _label_clean in {"address", "street addres"}:
        addr = str(profile.get("address") or answer_bank.get("Address") or answer_bank.get("Mailing Address") or "").strip()
        return addr or _location_full or None
    if "level of proficiency" in low and ("english" in low or "language" in low):
        return "Professional / Fluent (C1)" if _is_legacy_owner else None
    if "which of these have you used" in low or "ai language/framework" in low:
        return "Python, TypeScript/JavaScript, OpenAI/Anthropic/Gemini APIs, LangGraph, RAG, FastAPI, Docker" if _is_legacy_owner else None
    if "how did you hear" in low or "first hear" in low or "see or hear" in low or "hear about this" in low or "wie bist du auf" in low:
        return "Job Board"
    if "relocation" in low or "willing to relocate" in low or "open to relocat" in low:
        reloc = profile.get("willingToRelocate")
        if reloc is not None:
            return "Yes" if reloc else "No"
        return "Willing to relocate" if _is_legacy_owner else None
    if any(k in low for k in ("preferred work location", "preferred job location", "preferred location", "location preference", "preferred base location")):
        pref_loc = str(profile.get("preferredLocation") or "").strip()
        if pref_loc:
            return pref_loc
        locs = profile.get("preferredLocations")
        if isinstance(locs, list) and locs:
            return str(locs[0])
        return None
    if (
        "job location" in low or "work location" in low or "kindly apply if" in low
        or re.search(r"\b(?:comfortable|okay|ok|fine|able|willing)\b[^?]{0,40}\b(?:onsite|on-site|hybrid|in-office|in office|office)\b", low)
        or re.search(r"\b(?:onsite|on-site|hybrid|in-office|in office)\b[^?]{0,40}\b(?:works?|okay|ok|comfortable|acceptable|fine)\b", low)
    ) and (
        "?" in (label_text or "") or "if that works" in low or "kindly" in low
        or "comfortable" in low or "willing" in low or "okay" in low
    ):
        # Location/onsite willingness is answered from the candidate's stored preferences,
        # never assumed. Preferred city questions return the preferred location instead.
        onsite_pref = str(
            profile.get("onsitePreference") or profile.get("hybridPreference") or ""
        ).strip().lower()
        reloc_ok = str(profile.get("willingToRelocate")).strip().lower() in ("true", "yes", "1")
        if any(tok in onsite_pref for tok in ("no", "not", "unwill", "decline")):
            return "No"
        if onsite_pref and (reloc_ok or "acceptable" in onsite_pref or "open" in onsite_pref or "yes" in onsite_pref or onsite_pref == "preferred"):
            return "Yes"
        return None
    if ("office" in low or "onsite" in low or "on-site" in low) and (
        "days per week" in low or "days/week" in low or "days onsite" in low or "days on-site" in low
    ):
        if _is_india or (_city and _city.lower() == "remote"):
            return "No"
    # A "describe/explain…" work-authorisation prompt is free text, not a yes/no question.
    # Answering it with "Yes" because its trailing sentence says "if you would require
    # sponsorship" is a wrong-kind answer (MK-0002, 3 attempts 2026-12-29). Return the
    # grounded statement from the candidate's own work-authorisation facts instead.
    if re.match(r"^(?:please\s+)?(?:describe|explain|tell (?:us|me)|provide|specify|elaborate|list)\b", low) and any(
        k in low
        for k in ("right to work", "authorized to work", "authorised to work", "work authorization",
                  "work authorisation", "eligible to work", "permitted to work")
    ):
        if _country:
            tail = f"; I would require visa sponsorship for roles based outside {_country}" if _requires_sponsorship else ""
            return f"Authorized to work in {_country}{tail}."
        return None
    if "authorized to work in the country" in low:
        return "Yes" if _work_auth_in_role else ("No" if _requires_sponsorship is True else None)
    if ("require sponsorship" in low or re.search(r"require\w*.*?\bsponsor\w*", low)) and not re.match(
        r"^(?:please\s+)?(?:describe|explain|tell (?:us|me)|provide|specify|elaborate|list)\b", low
    ):
        if _requires_sponsorship is True:
            return "Yes"
        if _requires_sponsorship is False:
            return "No"
        return None
    if "ethnic" in low or low.strip(" *:") == "race" or "race or ethnicity" in low or "identify your race" in low:
        val = str(profile.get("race") or profile.get("ethnicity") or "").strip()
        return val or ("Asian" if _is_legacy_owner else None)
    if "sex/gender" in low or _label_clean == "gender" or "identify your sex" in low or re.search(r"\byour sex\b", low):
        val = str(profile.get("gender") or "").strip()
        return val or ("Male" if _is_legacy_owner else None)
    if _guard_category:
        return match_profile_value(label_text, profile)
    return (
        match_profile_value(label_text, profile)
        or (essay_fallback(label_text, company=company, job_title=job_title, profile=profile) if _is_legacy_owner else None)
    )


_YESNO_QUESTION_RE = re.compile(
    r"^(?:do you|are you|have you|has |can you|will you|did you|would you|is your|were you|do you possess)\b", re.I
)


def _answer_kind(value: str | None) -> str:
    """Classify a resolved value: yesno | number | empty | text."""
    low = (value or "").strip().lower()
    if not low:
        return "empty"
    if low in ("yes", "no") or low.startswith(("yes ", "yes,", "no ", "no,")):
        return "yesno"
    try:
        float(low.replace(",", "").replace("$", "").rstrip("+").split()[0])
        return "number"
    except (ValueError, IndexError):
        return "text"


def _yes_no_repair(label_text: str, answer: str | None, profile: dict[str, Any]) -> str | None:
    """Turn a wrong-kind answer on a Yes/No question into a truthful Yes/No derived from profile."""
    low = (label_text or "").lower().strip()
    if not _YESNO_QUESTION_RE.search(low):
        return None
    if guards.classify_question(label_text) == "export_control":
        return None  # export-control declarations are never auto-answered
    cid = str(profile.get("candidateId") or "").strip().upper()
    is_legacy_owner = (not cid) or (cid == "MK-0001")
    home_country = str(profile.get("country") or ("India" if is_legacy_owner and "country" not in profile else "")).strip().lower()
    if re.search(r"\b(?:live in|reside in|based in|located in)\b", low):
        if not home_country:
            return None
        return "Yes" if home_country in low else "No"
    if "are you from" in low:
        if not home_country:
            return None
        return "Yes" if home_country in low else "No"
    if "citizen" in low or "permanent resident" in low:
        if not home_country:
            return None
        return "Yes" if home_country in low else "No"
    if home_country and home_country in low:
        return None  # country-specific questions keep their own rules
    if "clearance" in low:
        if "obtain" in low:
            return "Yes" if is_legacy_owner or home_country in {"united states", "usa", "us"} else None
        return "No" if is_legacy_owner else None
    if "bachelor" in low or re.search(r"\bdegree\b", low):
        if any(k in low for k in ("have", "possess", "completed", "complete", "hold", "obtained", "earned")):
            deg = str(profile.get("degree") or "").strip().lower()
            if deg:
                return "Yes"
            return "Yes" if is_legacy_owner else None
        return None
    m = re.search(r"(\d+)\s*\+?\s*(?:or more\s+)?(?:years?|yrs?)\b", low)
    if m:
        try:
            have = float(str(profile.get("yearsOfExperience") or "0"))
        except ValueError:
            have = 0.0
        if have > 0:
            return "Yes" if have >= float(m.group(1)) else "No"
    if "willing to travel" in low or "able to travel" in low or "travel to" in low:
        return "Yes" if (is_legacy_owner or profile.get("willingToTravel")) else None
    if "relocat" in low:
        reloc = profile.get("willingToRelocate")
        if reloc is not None:
            return "Yes" if reloc else "No"
        return "Yes" if is_legacy_owner else None
    return None


def resolve_field_answer(
    label_text: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    company: str = "",
    job_title: str = "",
) -> str | None:
    """Resolve a field label to an answer, repairing wrong-kind answers on Yes/No questions.

    Wraps ``_resolve_field_answer`` (policy/EEO/profile/bank/essay resolution) and adds a
    Yes/No compatibility pass: when the question is phrased as a Yes/No question but the
    inner resolver returned a non-Yes/No value (a number for "Do you have 2+ years…?", a
    degree label for "Do you possess a Bachelor's Degree?"), the truthful Yes/No derived
    from the profile is returned instead.
    """
    answer = _resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title)
    if _answer_kind(answer) == "yesno":
        return answer
    repaired = _yes_no_repair(label_text, answer, profile)
    if repaired is not None:
        return repaired
    return answer


_GENERIC_PLACEHOLDERS = {
    "type here...",
    "type here",
    "start typing...",
    "start typing",
    "pick date...",
    "pick date",
    "hello@example.com...",
    "select...",
    "choose...",
}


def extract_field_label(root: Page | FrameLocator | Locator, field: Locator) -> str:
    """Extract readable text label for an input/select/textarea while ignoring generic placeholders and UUID names."""
    fid = field.get_attribute("id", timeout=1500) or ""
    candidates: list[str] = []
    if fid:
        try:
            lbl = root.locator(f'label[for="{fid}"]')
            if lbl.count() > 0:
                candidates.append((lbl.first.inner_text() or "").strip())
        except Exception:
            pass
    aria_val = (field.get_attribute("aria-label") or "").strip()
    if aria_val:
        candidates.append(aria_val)
    aria_by = (field.get_attribute("aria-labelledby") or "").strip()
    if aria_by:
        try:
            by_txt = field.evaluate(
                """(el, ids) => ids.split(/\\s+/).map(i => document.getElementById(i)?.innerText || '').join(' ').trim()""",
                aria_by,
            )
            if by_txt:
                candidates.append(str(by_txt).strip())
        except Exception:
            pass
    try:
        parent_lbl = field.evaluate(
            """el => {
              const aq = el.closest('.application-question');
              const aqLbl = aq ? aq.querySelector('.application-label') : null;
              if (aqLbl && aqLbl.innerText && aqLbl.innerText.trim()) return aqLbl.innerText.trim();
              const p = el.closest('.select__container, .select, [class*="fieldEntry"], .ashby-application-form-field-entry, [class*="_fieldEntry"], .field, .application-question, [data-field-id], fieldset, label')
                || el.closest('div:has(> label)');
              if (!p) return '';
              const ctrls = p.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]), select, textarea');
              if (ctrls.length > 1 && p.tagName !== 'LABEL') return '';
              const l = p.querySelector('label, legend');
              if (l && l.innerText && l.innerText.trim()) return l.innerText.trim();
              const sp = p.querySelector('span');
              return sp ? (sp.innerText || '').trim() : '';
            }"""
        )
        if parent_lbl:
            candidates.append(str(parent_lbl).strip())
    except Exception:
        pass
    for attr in ("placeholder", "name"):
        val = (field.get_attribute(attr) or "").strip()
        if not val:
            continue
        if attr == "placeholder" and val.lower() in _GENERIC_PLACEHOLDERS:
            continue
        if attr == "name" and re.match(r"^[0-9a-f-]{16,}$", val, re.I):
            continue
        candidates.append(val)

    for cand in candidates:
        low = cand.lower().strip()
        if low and low not in _SKIP_INPUT_LABELS and not low.startswith("clear "):
            return cand
    return ""


_NEVER_SKIP_BLOCKLIST = (
    "salary",
    "compensation",
    "hourly",
    "rate",
    "pay",
    "gpa",
    "grade",
    "degree",
    "school",
    "university",
    "college",
    "graduation",
    "year",
    "years",
    "clearance",
    "citizen",
    "citizenship",
    "visa",
    "sponsor",
    "authoriz",
    "authoris",
    "eligible",
    "right to work",
    "relocat",
    "email",
    "phone",
    "mobile",
    "linkedin",
    "github",
    "website",
    "url",
    "address",
    "street",
    "zip",
    "postal",
    "city",
    "state",
    "country",
    "start date",
    "available",
    "notice period",
    "gender",
    "race",
    "ethnic",
    "veteran",
    "disability",
    "spam",
    "what is",
    "solve",
    "equation",
    "calculate",
)


def never_skip_text_allowed(label_text: str, ftype: str = "") -> bool:
    """Return True when a declined-answer marker ('N/A') is safe for an unanswered required text box.

    Never applies to numeric/date/email/tel/url inputs or factual prompts (yes/no gates,
    clearance, salary, degree, GPA, visa, sponsorship, citizenship, authorization, or dates).
    """
    ft = (ftype or "").strip().lower()
    if ft in {"number", "date", "email", "tel", "url"}:
        return False
    low = (label_text or "").strip().lower()
    if not low:
        return False
    if any(k in low for k in _NEVER_SKIP_BLOCKLIST):
        return False
    if re.match(r"^(are you|do you|have you|did you|will you|can you|were you|is this|would you)\b", low):
        return False
    return True


def _option_matches(opt_txt: str, ans_low: str) -> bool:
    """Return True if a dropdown or radio option text semantically matches the intended answer."""
    opt_txt = (opt_txt or "").lower()
    ans_low = (ans_low or "").lower()
    if ans_low in {"no", "false"} and re.match(r"^no\b", opt_txt.strip()):
        # Long-form negative options: "No, I do not require adjustments", "No - I prefer not".
        return True
    first_word = re.split(r"[\s,—-]+", ans_low)[0] if ans_low else ""
    # Yes/No answers against long-form option statements (e.g. "I have never worked at X",
    # "I currently work at X as an employee") — a literal "No" option may not exist.
    if ans_low in {"no", "false", "never"} and re.search(r"\b(never|have not|haven t|do not|don t|not currently|no longer|none|no)\b", opt_txt):
        if not re.search(r"\b(i currently|currently work|currently employed|previously worked|previously been|i have worked|yes)\b", opt_txt):
            return True
    if ans_low in {"yes", "true"} and re.search(r"\b(yes|i have|i currently|i do|true)\b", opt_txt) and not re.search(r"\b(never|not|no)\b", opt_txt):
        return True
    sal_match = False
    if "120000" in ans_low or "120,000" in ans_low or "100,000" in ans_low:
        nums = [int(n.replace(",", "")) for n in re.findall(r"\b\d{2,3},\d{3}\b|\b\d{5,6}\b", opt_txt)]
        k_nums = [int(n) * 1000 for n in re.findall(r"\b(\d{2,3})k\b", opt_txt)]
        all_nums = nums + k_nums
        if len(all_nums) >= 2 and min(all_nums) <= 120000 <= max(all_nums):
            sal_match = True
        elif len(all_nums) == 1 and abs(all_nums[0] - 120000) <= 30000:
            sal_match = True
    yrs_range_match = False
    m_yrs = re.match(r"^(\d+)(?:\s*\+|\s*(?:years?|yrs?))?$", ans_low)
    yrs_num = int(m_yrs.group(1)) if m_yrs else None
    if yrs_num is not None:
        rng = re.search(r"(\d+)\s*(?:-|–|—|to)\s*(\d+)", opt_txt)
        if rng and int(rng.group(1)) <= yrs_num <= int(rng.group(2)):
            yrs_range_match = True
        else:
            plus = re.search(r"(\d+)\s*\+|at least\s+(\d+)|(\d+)\s+or more", opt_txt)
            if plus:
                bound = int(next(g for g in plus.groups() if g is not None))
                if bound <= yrs_num <= bound + 2:
                    yrs_range_match = True
    opt_base = re.sub(r"\s*\(\+\d+\)\s*$", "", opt_txt).strip()
    ans_base = re.sub(r"\s*\(\+\d+\)\s*$", "", ans_low).strip()
    return bool(
        opt_txt == ans_low
        or (ans_base and opt_base == ans_base)
        or yrs_range_match
        or (ans_low not in {"male", "india"} and ans_low in opt_txt)
        or (ans_low == "male" and (re.search(r"\b(male|man)\b", opt_txt) is not None or "decline" in opt_txt or "prefer not" in opt_txt))
        or (ans_low == "india" and (
            re.search(r"^india(\b|\s|\+)", opt_txt) is not None
            or re.search(r"\boutside (?:of )?(?:the )?(?:u\.?s\.?|united states)\b", opt_txt) is not None
        ))
        or ((ans_low.startswith("outside us") or ans_low == "not in the us") and (
            re.search(r"\boutside (?:of )?(?:the )?(?:u\.?s\.?|united states|north america)(?!\w)", opt_txt) is not None
            or re.search(r"\bnot in (?:the )?(?:u\.?s\.?|united states)(?!\w)", opt_txt) is not None
            or opt_txt in {"international", "non-us", "non us", "non-u.s.", "other", "none of the above", "not listed"}
        ))
        or (first_word in {"yes", "no", "india", "3", "email", "asian", "annually"} and opt_txt.startswith(first_word))
        or (ans_low == "job board" and any(p in opt_txt for p in ("job board", "greenhouse", "career", "online", "other")))
        or ("relocate" in ans_low and ("willing to relocat" in opt_txt or "open to relocat" in opt_txt or opt_txt.startswith("yes")))
        or ("sponsor" in ans_low and ("sponsor" in opt_txt or "visa" in opt_txt or opt_txt == "other"))
        or ("bachelor" in ans_low and (("bachelor" in opt_txt) or ("college degree" in opt_txt) or ("undergraduate" in opt_txt)))
        or ("college degree" in ans_low and "bachelor" in opt_txt)
        or (first_word == "no" and any(p in opt_txt for p in ("do not", "don't", "decline", "prefer not", "i am not", "not a", "not authorized", "none of the above")))
        or (first_word == "yes" and (opt_txt.strip() == "ja" or any(p in opt_txt for p in ("i agree", "agree", "acknowledge", "accept", "consent", "open to relocat", "willing to relocat", "stimme zu", "einverstanden"))))
        or (ans_low == "asian" and any(p in opt_txt for p in ("asian", "decline", "prefer not", "do not wish", "not to disclose")))
        or (ans_low == "3" and (re.search(r"\b3\b", opt_txt) is not None or any(r in opt_txt for r in ("2-4", "2 - 4", "2 to 4", "3-4", "3 - 4", "3 to 4", "3-5", "3 - 5", "3 to 5", "1-3", "1 - 3", "1 to 3", "3+", "4 years", "2+ years"))))
        or sal_match
    )


_EMPTY_REQUIRED_JS = """() => {
  const vis = (el) => !!(el && el.getClientRects().length > 0);
  const labelFor = (el) => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText || ''; }
    if (!t) {
      const ids = el.getAttribute('aria-labelledby') || '';
      t = ids.split(/\\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim();
    }
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) {
      const c = el.closest('[data-controller*="dropdown"], .select__container, .select, [class*="fieldEntry"], .application-question, .field, .ashby-application-form-field-entry, fieldset, li');
      const l = c ? c.querySelector('.application-label, label, legend, [class*="label"]') : null;
      if (l) t = l.innerText || '';
      // Only list-shaped containers (not a single question <li>) may borrow a label from
      // their parent; ascending from a Lever custom-question <li> picks the first sibling's
      // label and misreports which required field is empty.
      if (!t && c && c.tagName !== 'LI' && c.parentElement) {
        const outerLabel = c.parentElement.querySelector('label, legend, p, span[class*="label"], div[class*="label"]');
        if (outerLabel) t = outerLabel.innerText || '';
      }
    }
    if (!t) t = el.getAttribute('placeholder') || el.getAttribute('data-validation-message') || '';
    return t.replace(/\\s+/g, ' ').trim();
  };
  const els = document.querySelectorAll(
    'input[aria-required="true"], input[required], textarea[aria-required="true"], textarea[required], select[aria-required="true"], select[required]'
  );
  const checkedGroups = new Set();
  for (const el of els) {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'file' || type === 'hidden') continue;
    if (!vis(el)) continue;
    let empty = false;
    if (type === 'radio') {
      const rname = el.getAttribute('name') || '';
      const groupKey = rname || (el.closest('fieldset, [role="radiogroup"], .application-question, .field') || el).outerHTML.slice(0, 80);
      if (checkedGroups.has(groupKey)) continue;
      checkedGroups.add(groupKey);
      if (rname) {
        const anyChecked = Array.from(document.querySelectorAll('input[type="radio"]')).some(r => r.name === rname && r.checked);
        empty = !anyChecked;
      } else {
        const wrap = el.closest('fieldset, [role="radiogroup"], .application-question, .field');
        empty = wrap ? !wrap.querySelector('input[type="radio"]:checked') : !el.checked;
      }
    } else if (type === 'checkbox') {
      const cname = el.getAttribute('name') || '';
      if (cname && Array.from(document.querySelectorAll('input[type="checkbox"]')).filter(c => c.name === cname).length > 1) {
        if (checkedGroups.has('cb:' + cname)) continue;
        checkedGroups.add('cb:' + cname);
        empty = !Array.from(document.querySelectorAll('input[type="checkbox"]')).some(c => c.name === cname && c.checked);
      } else {
        empty = !el.checked;
      }
    } else if ((el.getAttribute('role') || '') === 'combobox') {
      if ((el.id || '').includes('iti-')) continue;
      const ctl = el.closest('.select__control');
      const chosen = ctl ? ctl.querySelector('.select__single-value, .select__multi-value__label') : null;
      empty = !(chosen && chosen.innerText.trim()) && !(el.value || '').trim();
    } else if (el.tagName === 'SELECT') {
      empty = !el.value;
    } else {
      empty = !(el.value || '').trim();
    }
    if (empty) return labelFor(el) || el.id || el.name || el.tagName;
  }
  return '';
}"""


def _is_legacy_owner_profile(profile: dict[str, Any] | None) -> bool:
    """True only for MK-0001 or legacy single-owner fixtures without a candidateId."""
    cid = str((profile or {}).get("candidateId") or "").strip().upper()
    return (not cid) or (cid == "MK-0001")


def _guess_binary_answer(question: str, profile: dict[str, Any] | None = None) -> str | None:
    """Best-effort Yes/No for a required binary choice the answer bank does not cover.

    For non-owner candidates, work-authorization and sponsorship questions are derived
    strictly from ``profile`` rather than assuming India/sponsorship defaults, and return
    ``None`` when the required fact is missing.
    """
    q = (question or "").lower()
    is_owner = _is_legacy_owner_profile(profile)
    home_country = str((profile or {}).get("country") or "").strip().lower()
    req_spons = (profile or {}).get("requiresSponsorship") if profile else None
    if re.search(r"(authori[sz]ed to work|legally (?:allowed|authori[sz]ed) to work|eligible to work|right to work|permitted to work)", q) and "sponsor" not in q:
        if not is_owner:
            if not home_country:
                return None
            asks_reside = bool(re.search(r"\b(country you reside|country in which you reside)\b", q))
            asks_us = bool(re.search(r"\b(united states|u\.?s\.?a?|u s|u s a)\b", q))
            home_is_us = home_country in {"united states", "united states of america", "usa", "us", "u.s."}
            if asks_reside and not asks_us:
                return "Yes"
            if asks_us:
                return "Yes" if home_is_us else "No"
            if home_country in q:
                return "Yes"
            return "No"
        if re.search(r"\b(india|indian|country you reside|country in which you reside)\b", q) and not re.search(r"(united states|u s|usa|u s a)", q):
            return "Yes"
        return "No"
    if re.search(r"without (?:visa )?sponsorship", q):
        if not is_owner:
            if isinstance(req_spons, bool):
                return "No" if req_spons else "Yes"
            return None
        return "No"
    if re.search(r"\b(us citizenship|u s citizen|citizen of the united states|federal government contract|require.*citizens?)\b", q):
        return "No"
    if re.search(r"\b(clearance|top secret|top-secret|cbp)\b", q):
        return "No"
    if re.search(r"\b(ph d|phd|doctorate|doctoral)\b", q):
        return "No"
    if re.search(r"\b(currently employed|previously employed|previously been employed|worked for|employee of|employee at|current or former employee|family member|family members|relatives?|relative)\b", q):
        return "No"
    if re.search(r"\b(sponsorship|sponsor|work visa|immigration|work permit)\b", q):
        if not is_owner:
            if isinstance(req_spons, bool):
                return "Yes" if req_spons else "No"
            return None
        return "Yes"
    if re.search(r"\b(authorize the company to text|contact me via text|sms notifications?)\b", q):
        return "No"
    if re.search(r"\b(experience|proficien\w*|familiar|built|worked with|understanding of)\b", q) and not re.search(
        r"\b(years?|yrs?|clearance|citizen|visa|sponsor|phd|doctorate|manager|lead a team|people management|healthcare|clinical|hipaa|aem|sap|salesforce|oracle|net|c\+\+|rust|golang|go\b|ruby|php|swift|kotlin|ios|android)\b",
        q,
    ):
        _skills = [str(s).strip().lower() for s in (profile or {}).get("skills") or [] if str(s).strip()]
        _skill_tokens = set(_skills) | {
            "sql", "relational database", "relational databases", "web application", "web applications",
            "frontend", "backend", "full stack", "full-stack", "testing", "debugging", "git",
            "github", "rest api", "rest apis", "api", "apis", "llm", "llms", "ai", "rag",
        }
        if any(re.search(rf"\b{re.escape(sk)}\b", q) for sk in _skill_tokens if len(sk) >= 2):
            return "Yes"
    if re.search(r"\b(agree|consent|acknowledge|permission|drug screen|drug screening|comfortable|willing|open to)\b", q):
        return "Yes"
    if re.search(r"\b(are you|do you|have you|did you|will you|can you|were you|is this|would you)\b", q):
        return "No"
    return None


def _fallback_option_text(options: list[str], question: str, profile: dict[str, Any]) -> str | None:
    """Pick the safest selectable option for an unanswered required select/radio group."""
    clean = [o.strip() for o in (options or []) if o and o.strip()]
    non_ph = [
        o for o in clean
        if not re.match(r"^[-–—\s]*(?:select|choose|please|none selected|pick)\b", o.strip(), re.I)
        and not re.match(r"^[-–—]+$", o.strip())
    ]
    if not non_ph:
        return None
    lows = [o.lower() for o in non_ph]
    if any(x in ("yes", "no", "i agree", "agree", "no, i do not agree", "disagree", "yes, i consent to be recorded") for x in lows):
        g = _guess_binary_answer(question, profile)
        if g is not None:
            if g == "Yes":
                want: tuple[str, ...] = ("yes", "i agree", "agree", "consent", "authorize", "acknowledge")
                neg: tuple[str, ...] = ("no", "do not", "opt out", "decline", "disagree", "not agree")
            else:
                want = ("no", "do not", "opt out", "decline", "disagree")
                neg = ()
            # exact / prefix matches first so "No, I do not agree" never satisfies a Yes intent
            for o, lw in zip(non_ph, lows):
                if any(lw == w or lw.startswith(w + " ") or lw.startswith(w + ",") for w in want):
                    return o
            for o, lw in zip(non_ph, lows):
                if any(w in lw for w in want) and not (neg and any(n in lw for n in neg)):
                    return o
    prefs = []
    for key in ("city", "state", "region", "country"):
        v = str(profile.get(key) or "").strip().lower()
        if v and v != "remote":
            prefs.append(v)
    prefs.append("remote")
    if _is_legacy_owner_profile(profile):
        prefs += ["india", "pune", "maharashtra", "bengaluru", "bangalore", "hyderabad"]
    for pref in prefs:
        pat = re.compile(rf"(?<!\w){re.escape(pref)}(?!\w)")
        for o, lw in zip(non_ph, lows):
            if pat.search(lw):
                return o
    for token in ("other", "n/a", "prefer not", "no preference", "none"):
        for o, lw in zip(non_ph, lows):
            if lw.startswith(token) or token in lw:
                return o
    if guards.is_protected(question):
        return None
    if not _is_legacy_owner_profile(profile) and re.search(
        r"\b(location|city|state|province|country|office|reside|residence|based in|region)\b",
        question or "",
        re.I,
    ):
        return None
    return non_ph[0]

def first_empty_required(root) -> str:
    """Return the label of the first visible, required, still-empty control, or ''."""
    try:
        res = root.locator("body").first.evaluate(_EMPTY_REQUIRED_JS)
        return res.strip() if isinstance(res, str) else ""
    except Exception:
        return ""


def _menu_options(scope, page: Page | None = None, cb_id: str = ""):
    """Options inside a visible react-select menu or ARIA listbox.

    A global `[role="option"]` query is poisoned by the phone country picker,
    which renders ~246 options and sits on the same page. Scoping to
    `.select__menu` (or the combobox's own `react-select-N-listbox`) is what
    makes options findable.

    When ``scope`` is a ``FrameLocator``, queries must stay inside that iframe.
    When ``scope`` is a top-level form ``Locator`` (e.g. MyGreenhouse's
    ``form#application-form``) and the site renders ``react-select`` menus
    into a ``document.body`` portal, fall back to ``page`` if ``scope`` has no
    visible menu.
    """
    scopes = [scope]
    if page is not None and scope is not page and not isinstance(scope, FrameLocator):
        scopes.append(page)

    _cb = (cb_id or "").strip()
    if _cb:
        _base = re.sub(r"-input$", "", _cb)
        for lb_sel in (
            f'#{_base}-listbox:visible [role="option"]',
            f'#react-select-{_base}-listbox:visible [role="option"]',
        ):
            for sc in scopes:
                try:
                    loc = sc.locator(lb_sel)
                    if loc.count() > 0:
                        return loc
                except Exception:
                    pass

    for sc in scopes:
        try:
            menu = sc.locator(".select__menu:visible")
            if menu.count() > 0:
                return menu.last.locator('[role="option"]')
        except Exception:
            pass
    # Fall back only to options inside a visible non-phone ARIA listbox.
    for sc in scopes:
        for lb_sel in ('[role="listbox"]:not(.iti__country-list):visible', '[role="listbox"]:visible'):
            try:
                listbox = sc.locator(lb_sel)
                if listbox.count() > 0:
                    return listbox.last.locator('[role="option"]')
            except Exception:
                pass
    return scope.locator('.select__menu:visible [role="option"]')


def _option_texts(opts) -> list[str]:
    """Read all option labels in one JS round-trip (never waits on a stale locator)."""
    try:
        texts = opts.evaluate_all("els => els.map(e => (e.innerText || '').trim())")
        return [str(t or "") for t in (texts or [])]
    except Exception:
        return []


def _combo_value_text(cb) -> str:
    """Return the currently selected text of a react-select combobox, or ''."""
    try:
        return str(
            cb.evaluate(
                "el => (el.closest('.select__control')?.querySelector('.select__single-value, .select__multi-value__label')?.innerText || '').trim()"
            )
            or ""
        ).strip()
    except Exception:
        return ""


def _click_option(opt, root) -> bool:
    """Click a dropdown option, falling back to synthetic DOM mouse events.

    On tall embedded Greenhouse iframes Playwright's actionability check ("waiting
    for element to be stable") times out even though the option is rendered; the
    DOM mouse-event sequence react-select listens for still selects it.
    """
    try:
        opt.click(force=True, timeout=2000)
        return True
    except Exception:
        pass
    try:
        opt.evaluate(
            "el => { const o = {bubbles: true, cancelable: true, view: window};"
            " for (const t of ['mousedown', 'mouseup', 'click']) el.dispatchEvent(new MouseEvent(t, o)); }"
        )
        return True
    except Exception:
        return False


def _keyboard_pick(cb, page, root, text: str, ans_low: str, cb_id: str = "") -> bool:
    """Pick an option in a react-select combobox using only the keyboard.

    Pointer clicks inside tall embedded Greenhouse iframes time out on Playwright's
    stability check, and synthetic mouse events on options do not register with
    react-select. The keyboard path does: focus -> ArrowDown opens the list ->
    ArrowDown to the matching option -> Enter, or type to filter then Enter.
    """
    try:
        cb.evaluate("el => el.focus()")
        # An earlier failed attempt leaves its search text in the input ("India"),
        # and typing then filters on "IndiaYes" which matches nothing. Clear first.
        page.keyboard.press("Meta+a" if sys.platform == "darwin" else "Control+a")
        page.keyboard.press("Backspace")
        page.wait_for_timeout(80)
    except Exception:
        return False

    try:
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(300)
        opts = _menu_options(root, page=page, cb_id=cb_id)
        if opts.count() > 0:
            texts = _option_texts(opts)[:30]
            match_idx = -1
            for j, t in enumerate(texts):
                if _option_matches(t.lower(), ans_low):
                    match_idx = j
                    break
            if os.environ.get("MK_DEBUG_FILL"):
                logger.debug("[DEBUG kbpick] ans_low=%r opts=%d match_idx=%d", ans_low, opts.count(), match_idx)
            if match_idx >= 0:
                for _ in range(match_idx):
                    page.keyboard.press("ArrowDown")
                    page.wait_for_timeout(60)
                page.keyboard.press("Enter")
                page.wait_for_timeout(200)
                if _combo_value_text(cb):
                    return True

        # Fallback: clear, type the answer text to filter, confirm top match with Enter.
        try:
            cb.evaluate("el => el.focus()")
            page.keyboard.press("Meta+a" if sys.platform == "darwin" else "Control+a")
            page.keyboard.press("Backspace")
        except Exception:
            pass
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(120)
        page.keyboard.type(text, delay=20)
        page.wait_for_timeout(400)
        opts = _menu_options(root, page=page, cb_id=cb_id)
        texts = _option_texts(opts)[:10]
        if os.environ.get("MK_DEBUG_FILL"):
            logger.debug("[DEBUG kbpick-type] text=%r opts=%r", text, texts)
        if texts and _option_matches(texts[0].lower(), ans_low):
            page.keyboard.press("Enter")
            page.wait_for_timeout(200)
            return bool(_combo_value_text(cb))
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False
    except Exception:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def _commit_dropdown_choice(page: Page, root: Page | FrameLocator | Locator, answer: str) -> bool:
    """Commit an option after typing into a searchable select.

    Greenhouse's React board renders required yes/no questions as ordinary text
    inputs; typing the answer only filters an option list, which then has to be
    clicked. Without this the field looks filled in the DOM snapshot but the form
    state is empty and submit fails validation.
    """
    ans_low = (answer or "").strip().lower()
    if not ans_low:
        return False

    for attempt in range(3):
        try:
            opts = _menu_options(root, page=page)
            if opts.count() == 0 and attempt == 0:
                try:
                    page.keyboard.press("ArrowDown")
                except Exception:
                    pass
                page.wait_for_timeout(200)
                opts = _menu_options(root, page=page)
            if opts.count() == 0:
                page.wait_for_timeout(250 + attempt * 150)
                opts = _menu_options(root, page=page)
            if opts.count() == 0:
                continue
            for j, opt_txt in enumerate(_option_texts(opts)[:300]):
                if _option_matches(opt_txt.lower(), ans_low):
                    _click_option(opts.nth(j), root)
                    page.wait_for_timeout(120)
                    return True
            # An open list with no textual match: take the first option only when
            # the answer is a bare yes/no and the first option really is that value.
            if ans_low in {"yes", "no"}:
                _texts = _option_texts(opts)
                if _texts and _option_matches(_texts[0].lower(), ans_low):
                    _click_option(opts.nth(0), root)
                    page.wait_for_timeout(120)
                    return True
        except Exception:
            return False
    return False


def _semantic_question(snapshot: Any, field: Any, existing_label: str = "") -> str:
    """Canonical question phrase for a label-less control via semantic snapshot classification.

    Only used when ``MK_SEMANTIC_FILL=1`` (snapshot passed in by the wrapper). Only engages for
    controls whose own label is missing or just a technical name/id identifier
    (``assist.should_assist``). Never answers: the phrase is resolved by the ordinary
    ``resolve_field_answer`` pipeline.
    """
    if snapshot is None:
        return ""
    try:
        from core.forms import assist

        if not assist.should_assist(snapshot, field, existing_label):
            return ""
        return assist.question_for(snapshot, field) or ""
    except Exception:
        return ""


def fill_form_fields(
    root: Page | FrameLocator | Locator,
    page: Page,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None = "logs/unknown_questions.json",
    job_title: str = "",
    company: str = "",
    require_all_required: bool = False,
) -> tuple[bool, int, str]:
    """Fill visible controls using core.common rules; optionally audit semantic snapshots.

    Two independent flags:

    * ``MK_SEMANTIC_FORMS=1`` — capture a snapshot before and after filling and write an audit
      record to ``logs/forms/snapshot_audit.jsonl`` (observability only).
    * ``MK_SEMANTIC_FILL=1`` — additionally pass the pre-fill snapshot into the filler so
      **label-less** controls can be resolved via deterministic classification (canonical key
      -> canonical question -> existing answer resolver). Never fabricates answers and never
      records synthetic labels as unknown questions.

    With both flags off, behaviour and the returned ``(ok, filled_count, skip_reason)`` are
    identical to the pre-semantic implementation.
    """
    from core.forms import integration as semantic

    try:
        from core.forms.assist import semantic_fill_enabled
    except Exception:  # pragma: no cover - defensive
        semantic_fill_enabled = lambda: False  # noqa: E731

    audit_on = semantic.semantic_forms_enabled()
    fill_on = bool(semantic_fill_enabled())
    if not audit_on and not fill_on:
        return _fill_form_fields_impl(
            root, page, answer_bank, profile, answers_path, job_title, company, require_all_required
        )
    tracker, pre_snapshot = semantic.capture(page)
    outcome: tuple[bool, int, str] | None = None
    try:
        if fill_on:
            outcome = _fill_form_fields_impl(
                root, page, answer_bank, profile, answers_path, job_title, company,
                require_all_required, semantic_snapshot=pre_snapshot,
            )
        else:
            outcome = _fill_form_fields_impl(
                root, page, answer_bank, profile, answers_path, job_title, company, require_all_required
            )
        return outcome
    finally:
        if audit_on:
            try:
                semantic.finish_audit(
                    page, tracker=tracker, pre_snapshot=pre_snapshot, outcome=outcome,
                    job_title=job_title, company=company,
                )
            except Exception:  # noqa: BLE001 - audit must never break the fill path
                pass


def _attr(loc: Any, name: str, timeout: int = 3000) -> Any:
    """get_attribute with a bounded timeout; falls back for test doubles without ``timeout``."""
    try:
        return loc.get_attribute(name, timeout=timeout)
    except TypeError:
        try:
            return loc.get_attribute(name)
        except Exception:
            return None
    except Exception:
        return None


def _fill_form_fields_impl(
    root: Page | FrameLocator | Locator,
    page: Page,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None = "logs/unknown_questions.json",
    job_title: str = "",
    company: str = "",
    require_all_required: bool = False,
    semantic_snapshot: Any = None,
) -> tuple[bool, int, str]:
    """Fill visible file, text, select, combobox, radio, and checkbox controls using core.common rules.

    Returns (ok, filled_count, skip_reason).
    """
    filled = 0

    dismiss_cookie_banner(page)

    # 1. File uploads (title-aware resume variant)
    resume_path = select_resume_for_job(job_title, profile)
    file_inputs = root.locator('input[type="file"]')
    resume_uploaded = False
    for idx in range(file_inputs.count()):
        fi = file_inputs.nth(idx)
        try:
            fid_low = (_attr(fi, "id", 3000) or "").lower()
            fname_low = (_attr(fi, "name", 3000) or "").lower()
            accept_low = (_attr(fi, "accept", 3000) or "").lower()
            ctx_lbl = str(
                fi.evaluate(
                    "el => (el.closest('div')?.parentElement?.innerText || el.closest('div')?.parentElement?.textContent || '').slice(0, 140)"
                )
                or ""
            ).lower()
            _is_img_only = bool(accept_low) and any(
                tok in accept_low for tok in ("image/", ".jpg", ".jpeg", ".png", ".gif", ".bmp")
            ) and not any(tok in accept_low for tok in (".pdf", ".doc", "application/pdf"))
            _is_aux_or_template = (
                "{{" in accept_low
                or "{{" in ctx_lbl
                or "covershot" in accept_low
                or "covershot" in ctx_lbl
                or "covershot" in fid_low
                or "covershot" in fname_low
                or "autofill" in ctx_lbl
                or "cover" in fid_low
                or "cover" in fname_low
                or "cover" in ctx_lbl
                or "photo" in fid_low
                or "photo" in fname_low
                or "avatar" in fid_low
                or "avatar" in fname_low
                or _is_img_only
            )
            if _is_aux_or_template:
                continue
            if fi.evaluate("el => Boolean(el.files && el.files.length)"):
                resume_uploaded = True
                continue
        except Exception:
            pass
        if resume_path and Path(resume_path).exists():
            try:
                try:
                    fi.set_input_files(str(Path(resume_path).resolve()), timeout=10000)
                except TypeError:  # simple test doubles accept only the path
                    fi.set_input_files(str(Path(resume_path).resolve()))
                filled += 1
                resume_uploaded = True
                page.wait_for_timeout(400)
            except (PlaywrightError, OSError) as exc:
                logger.warning("Form file upload failed (%s)", type(exc).__name__)
                # A re-rendered or detached file input makes get_attribute time out — never let
                # that escape and abort the whole pass (one bad Greenhouse form otherwise
                # re-fails as the head of the queue on every cycle). Also do not abort on an
                # optional secondary attachment input once the resume is already attached.
                is_req_file = (_attr(fi, "required", 2500) is not None
                               or _attr(fi, "aria-required", 2500) == "true")
                if is_req_file or (require_all_required and not resume_uploaded):
                    return False, filled, "resume_upload_failed"
        elif require_all_required:
            if _attr(fi, "required", 2500) is not None:
                return False, filled, "manual_upload_required"

    # 2. Text / email / tel / url / number / date / textarea inputs (skip role="combobox" handled cleanly in Step 4)
    inputs = root.locator(
        'input[type="text"], input[type="email"], input[type="tel"], input[type="url"], input[type="number"], input[type="date"], textarea'
    )
    for idx in range(inputs.count()):
        if idx >= inputs.count():
            break
        try:
            field = inputs.nth(idx)
            if not field.is_visible(timeout=1500) or (field.input_value(timeout=1500) or "").strip():
                continue
            _role = (field.get_attribute("role", timeout=1500) or "").lower()
            if _role == "combobox":
                # react-select / custom select widgets are handled in step 4. A plain text
                # input that only carries role=combobox (Greenhouse custom questions with
                # autocomplete suggestions) must be typed into here, not skipped.
                try:
                    _is_select_widget = bool(
                        field.evaluate("el => !!el.closest('.select__control, .select__container, .select')")
                    )
                except Exception:
                    _is_select_widget = True
                if _is_select_widget:
                    continue
            label_text = extract_field_label(root, field)
            semantic_only = False
            if semantic_snapshot is not None:
                _q = _semantic_question(semantic_snapshot, field, label_text)
                if _q:
                    label_text = _q
                    semantic_only = True
            if not label_text:
                continue
            low_lbl = label_text.lower()
            if "text messages" in low_lbl or "sms" in low_lbl:
                continue

            val = resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title)
            if val is not None:
                fill_val = str(val)
                ftype = (field.get_attribute("type", timeout=1500) or "").lower()
                ph_low = (field.get_attribute("placeholder", timeout=1500) or "").lower()
                if ftype == "email" and "@" not in fill_val:
                    _prof_email = str(profile.get("email") or "").strip()
                    if "@" in _prof_email:
                        fill_val = _prof_email
                    else:
                        continue
                if (ftype == "date" or "pick date" in ph_low):
                    if "graduation" in low_lbl:
                        # A year alone cannot establish the actual graduation month and day.
                        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fill_val):
                            continue
                    elif not any(k in low_lbl for k in ("graduation", "birth", "end date")):
                        from datetime import date as _date
                        fill_val = _date.today().isoformat()
                elif ftype == "number" or (
                    any(w in low_lbl for w in ("salary", "compensation", "hourly", "amount", "years", "gpa", "cgpa"))
                    and ("$" in fill_val or "numerical" in low_lbl or "numeric" in low_lbl or "gpa" in low_lbl or "/" in fill_val)
                ):
                    digits = re.findall(r"\d[\d,]*(?:\.\d+)?", fill_val)
                    if digits:
                        fill_val = digits[0].replace(",", "")
                try:
                    verified = safe_fill_text(field, fill_val, page)
                    # A text input may be a searchable select: typing only filters,
                    # so the matching option still has to be chosen. Only invoke when the
                    # input did not stick or advertises combobox/autocomplete semantics.
                    _is_auto = (
                        not verified
                        or _role == "combobox"
                        or bool(
                            _attr(field, "aria-autocomplete", 800)
                            or _attr(field, "aria-controls", 800)
                            or _attr(field, "aria-owns", 800)
                            or _attr(field, "aria-haspopup", 800)
                        )
                    )
                    if _is_auto and len(fill_val) <= 30:
                        if _commit_dropdown_choice(page, root, fill_val):
                            verified = True
                    if verified:
                        filled += 1
                    else:
                        logger.debug("stuck value on %r: wanted %r", label_text[:60], fill_val[:40])
                        is_req_text = (
                            field.get_attribute("required", timeout=1500) is not None
                            or field.get_attribute("aria-required", timeout=1500) == "true"
                        )
                        if require_all_required and is_req_text:
                            return False, filled, f"field_fill_failed: {label_text}"
                    if "pick date" in ph_low:
                        page.keyboard.press("Escape")
                except PlaywrightError as exc:
                    logger.debug("Text field fill error on %r: %s", label_text[:60], type(exc).__name__)
            else:
                if semantic_only:
                    # Classification-derived synthetic label could not be resolved through the
                    # verified bank/profile pipeline: skip silently (as the label-less field was
                    # skipped before) instead of recording a synthetic unknown question.
                    continue
                record_unknown(label_text, answer_bank, path=answers_path)
                is_required = (
                    field.get_attribute("required", timeout=1500) is not None
                    or field.get_attribute("aria-required", timeout=1500) == "true"
                )
                if is_required:
                    ftype_req = (field.get_attribute("type", timeout=1500) or "").lower()
                    if os.environ.get("MK_NEVER_SKIP") == "1" and never_skip_text_allowed(label_text, ftype_req):
                        # Free-text only. A neutral non-claim ("N/A") is a declined
                        # answer, not an invented fact — never do this for yes/no,
                        # clearance, degree, salary or any factual field.
                        try:
                            field.fill("N/A")
                            filled += 1
                            logger.info("[never-skip] filled N/A: %r", label_text[:70])
                            continue
                        except PlaywrightError:
                            pass
                    if require_all_required:
                        logger.debug(
                            "unanswered required text label=%r type=%r name=%r id=%r",
                            label_text,
                            ftype_req,
                            field.get_attribute("name", timeout=1500),
                            field.get_attribute("id", timeout=1500),
                        )
                        return False, filled, f"unanswered_required_question: {label_text}"
        except PlaywrightError as _exc:
            # Stale/detached locator after DOM re-render — skip this field, keep going.
            logger.debug("text-skip idx=%d err=%s", idx, str(_exc).splitlines()[0][:120])
            continue

    # 3. Native <select> elements
    selects = root.locator("select")
    for idx in range(selects.count()):
        if idx >= selects.count():
            break
        sel = selects.nth(idx)
        if not sel.is_visible():
            continue
        label_text = extract_field_label(root, sel)
        semantic_only = False
        if semantic_snapshot is not None:
            _q = _semantic_question(semantic_snapshot, sel, label_text)
            if _q:
                label_text = _q
                semantic_only = True
        if not label_text:
            continue
        ans = resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title)
        if ans:
            selected_ok = False
            try:
                sel.select_option(label=ans)
                filled += 1
                selected_ok = True
            except PlaywrightError:
                opts = sel.locator("option")
                ans_low = ans.strip().lower()
                for j in range(opts.count()):
                    opt_txt = (opts.nth(j).inner_text() or "").strip()
                    if _option_matches(opt_txt.lower(), ans_low):
                        try:
                            sel.select_option(label=opt_txt)
                            filled += 1
                            selected_ok = True
                        except PlaywrightError:
                            pass
                        break
            if not selected_ok and require_all_required and (
                sel.get_attribute("required") is not None or sel.get_attribute("aria-required") == "true"
            ):
                return False, filled, f"unanswered_required_question: {label_text}"
        else:
            if semantic_only:
                continue
            record_unknown(label_text, answer_bank, path=answers_path)
            _opts_all = []
            try:
                _o = sel.locator("option")
                _opts_all = [(_o.nth(k).inner_text() or "").strip() for k in range(_o.count())]
            except PlaywrightError:
                pass
            _fb = _fallback_option_text(_opts_all, label_text, profile)
            _fb_ok = False
            if _fb:
                try:
                    sel.select_option(label=_fb)
                    filled += 1
                    _fb_ok = True
                    logger.info("[fallback-select] %r -> %r", label_text[:60], _fb[:40])
                except PlaywrightError:
                    pass
            if require_all_required and not _fb_ok and (
                sel.get_attribute("required") is not None or sel.get_attribute("aria-required") == "true"
            ):
                logger.debug("unanswered select label=%r name=%r id=%r options=%r", label_text, sel.get_attribute("name"), sel.get_attribute("id"), _opts_all[:8])
                return False, filled, f"unanswered_required_question: {label_text}"

    # 4. React-Select / ARIA combobox inputs (input[role="combobox"] / button[role="combobox"])
    combos = root.locator('input[role="combobox"]:visible, button[role="combobox"][aria-label]:visible')
    for idx in range(combos.count()):
        if idx >= combos.count():
            break
        cb = combos.nth(idx)
        cb_id = cb.get_attribute("id") or ""
        if "iti-" in cb_id:
            continue
        try:
            existing_val = str(
                cb.evaluate(
                    "el => (el.closest('.select__control')?.querySelector('.select__single-value, .select__multi-value__label')?.innerText || '').trim()"
                )
                or ""
            )
            if existing_val:
                continue
        except Exception:
            pass
        label_text = extract_field_label(root, cb)
        semantic_only = False
        if semantic_snapshot is not None:
            _q = _semantic_question(semantic_snapshot, cb, label_text)
            if _q:
                label_text = _q
                semantic_only = True
        if not label_text or label_text.lower() in {"search", "no country selected"}:
            continue
        ans = resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title)
        if not ans:
            if semantic_only:
                continue
            record_unknown(label_text, answer_bank, path=answers_path)
            is_req = (
                cb.get_attribute("aria-required") == "true"
                or cb.get_attribute("required") is not None
                or "*" in label_text
                or "✱" in label_text
            )
            if require_all_required and is_req:
                logger.debug("[DBG combo] label=%r id=%r aria-label=%r", label_text, cb.get_attribute("id"), cb.get_attribute("aria-label"))
                return False, filled, f"unanswered_required_question: {label_text}"
            continue
        try:
            page.keyboard.press("Escape")
            # Click the inner input FIRST. On Greenhouse's remix-css react-select the
            # control wrapper swallows the click (menu stays closed, aria-expanded
            # false), while clicking the input itself opens the option list — that
            # asymmetry left every embedded-board React-select question blank.
            try:
                cb.scroll_into_view_if_needed(timeout=1500)
                cb.click(force=True, timeout=2000)
            except Exception:
                pass
            page.wait_for_timeout(350)
            opts = _menu_options(root, page=page, cb_id=cb_id)
            if opts.count() == 0:
                ctrl = cb.locator('xpath=ancestor::div[contains(@class,"select__control")][1]').first
                if ctrl.count() and ctrl.is_visible():
                    try:
                        ctrl.scroll_into_view_if_needed(timeout=1500)
                        ctrl.click(force=True, timeout=2000)
                    except Exception:
                        pass
                page.wait_for_timeout(300)
                opts = _menu_options(root, page=page, cb_id=cb_id)
            if opts.count() == 0:
                page.wait_for_timeout(200)
                opts = _menu_options(root, page=page, cb_id=cb_id)
            ans_low = ans.strip().lower()
            picked = False
            if os.environ.get("MK_DEBUG_FILL"):
                logger.debug("[DEBUG combo-open] %r opts=%d texts=%r", label_text[:50], opts.count(), _option_texts(opts)[:5])
            if opts.count() == 0:
                # Long embedded Greenhouse iframes are never "stable" for Playwright's
                # scroll-into-view check, so pointer clicks time out silently and the
                # react-select question stayed blank. Focus + ArrowDown + type + Enter
                # is the keyboard path react-select always supports.
                _fw = re.split(r"[\s,—-]+", ans.strip())[0]
                _type_str = (
                    "Outside" if ans_low.startswith("outside us") else (
                        _fw if _fw.lower() in {"yes", "no", "india", "male", "asian"} else (
                            str(profile.get("city") or ans or "")[:24] if "location" in label_text.lower() and "working" not in label_text.lower() else ans[:24]
                        )
                    )
                )
                if _keyboard_pick(cb, page, root, _type_str, ans.strip().lower(), cb_id=cb_id):
                    filled += 1
                    picked = True
                else:
                    try:
                        cb.evaluate("el => el.focus()")
                        page.keyboard.press("ArrowDown")
                        page.wait_for_timeout(350)
                    except Exception:
                        pass
                    opts = _menu_options(root, page=page, cb_id=cb_id)
            for j, opt_txt in enumerate(_option_texts(opts)[:300]):
                if _option_matches(opt_txt.lower(), ans_low):
                    _click_option(opts.nth(j), root)
                    page.wait_for_timeout(180)
                    if _combo_value_text(cb):
                        filled += 1
                        picked = True
                        break
            if not picked and str(cb.evaluate("e => e.tagName") or "INPUT").upper() == "INPUT":
                fw = re.split(r"[\s,—-]+", ans.strip())[0]
                type_str = (
                    "Outside" if ans_low.startswith("outside us") else (
                        fw if fw.lower() in {"yes", "no", "india", "male", "asian"} else (
                            str(profile.get("city") or ans or "")[:24] if "location" in label_text.lower() and "working" not in label_text.lower() else ans[:24]
                        )
                    )
                )
                try:
                    cb.fill(type_str)
                except Exception:
                    try:
                        cb.evaluate("el => el.focus()")
                        page.keyboard.type(type_str, delay=15)
                    except Exception:
                        pass
                opts2 = _menu_options(root, page=page, cb_id=cb_id)
                for _poll in range(8):
                    page.wait_for_timeout(250)
                    opts2 = _menu_options(root, page=page, cb_id=cb_id)
                    if opts2.count() > 0:
                        break
                if opts2.count() == 0 and any(k in label_text.lower() for k in ("currently live", "currently located", "country")):
                    loc_query = str(profile.get("country") or ans or "").strip()
                    if loc_query:
                        try:
                            cb.fill(loc_query)
                        except Exception:
                            try:
                                page.keyboard.type(loc_query, delay=15)
                            except Exception:
                                pass
                    for _poll in range(6):
                        page.wait_for_timeout(250)
                        opts2 = _menu_options(root, page=page, cb_id=cb_id)
                        if opts2.count() > 0:
                            break
                for j, opt_txt in enumerate(_option_texts(opts2)[:40]):
                    if _option_matches(opt_txt.lower(), ans_low) or (
                        # Typed city autocomplete ("Mumbai, Maharashtra, India"): the
                        # filter already narrowed the list to the right places, so the
                        # first option is the matching city. Never generalize this to
                        # state/country pickers — that fabricated a residence.
                        any(k in label_text.lower() for k in ("currently located", "currently live", "location", "city"))
                        and "state" not in label_text.lower()
                    ):
                        _click_option(opts2.nth(j), root)
                        page.wait_for_timeout(180)
                        if _combo_value_text(cb):
                            filled += 1
                            picked = True
                            break
            if not picked:
                # Every pointer click on the option failed to commit (react-select in
                # tall iframes ignores synthetic mouse events). Give the keyboard path
                # one clean attempt: focus, ArrowDown, type the answer, Enter.
                _fw2 = re.split(r"[\s,—-]+", ans.strip())[0]
                _ts2 = _fw2 if _fw2.lower() in {"yes", "no", "india", "male", "asian"} else (
                    str(profile.get("city") or ans or "")[:24] if "location" in label_text.lower() and "working" not in label_text.lower() else ans[:24]
                )
                if _keyboard_pick(cb, page, root, _ts2, ans_low, cb_id=cb_id):
                    filled += 1
                    picked = True
            if not picked:
                # List-constrained questions whose true value is absent from the site's
                # fixed option list (Greenhouse's school picker omits most Indian
                # colleges) still block submission if left blank. "Other" is a neutral,
                # non-claiming fallback — never a fabricated fact — so take it when the
                # list offers one.
                low_lbl2 = (label_text or "").lower()
                if not any(k in low_lbl2 for k in ("salary", "compensation", "hourly", "rate", "amount", "currency", "visa", "sponsor", "country", "state", "degree")):
                    try:
                        cb.fill("")
                        page.wait_for_timeout(150)
                        cb.fill("Other")
                        page.wait_for_timeout(700)
                        opts3 = _menu_options(root, page=page, cb_id=cb_id)
                        for j, _ot_raw in enumerate(_option_texts(opts3)[:12]):
                            ot = _ot_raw.lower()
                            if ot == "other" or ot.startswith("other ") or ot.startswith("other,") or ot.startswith("other ("):
                                _click_option(opts3.nth(j), root)
                                page.wait_for_timeout(150)
                                if _combo_value_text(cb):
                                    filled += 1
                                    picked = True
                                break
                    except Exception:
                        pass
            if not picked:
                page.keyboard.press("Escape")
                is_req = (
                    cb.get_attribute("aria-required") == "true"
                    or cb.get_attribute("required") is not None
                    or "*" in label_text
                    or "✱" in label_text
                )
                if require_all_required and is_req:
                    return False, filled, f"unanswered_required_question: {label_text}"
            if os.environ.get("MK_DEBUG_FILL"):
                logger.debug(
                    "[DEBUG combo] %r ans=%r opts=%d picked=%s value=%r",
                    label_text[:55],
                    ans,
                    opts.count(),
                    picked,
                    _combo_value_text(cb),
                )
        except Exception as _combo_exc:
            if os.environ.get("MK_DEBUG_FILL"):
                logger.debug("[DEBUG combo-exc] %r: %s", label_text[:60], str(_combo_exc).splitlines()[0][:140])
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass

    # 5. Radio groups (fieldset + [role="radiogroup"] + Ashby custom fieldEntry radio groups)
    groups = root.locator('fieldset, [role="radiogroup"], .ashby-application-form-field-entry, [class*="_fieldEntry"]')
    for idx in range(groups.count()):
        if idx >= groups.count():
            break
        grp = groups.nth(idx)
        if not grp.is_visible():
            continue
        if grp.locator('input[type="radio"], [role="radio"]').count() == 0:
            continue
        already = bool(
            grp.evaluate(
                """el => [...el.querySelectorAll('input[type="radio"]')].some(i => i.checked)
                     || [...el.querySelectorAll('[role="radio"]')].some(r => r.getAttribute('aria-checked') === 'true')"""
            )
        )
        if already:
            continue
        q_text = str(
            grp.evaluate(
                """el => {
                  const leg = el.querySelector('legend');
                  if (leg && leg.innerText.trim()) return leg.innerText.trim();
                  const qTitle = el.querySelector('label[class*="question-title"], label[class*="_heading"]');
                  if (qTitle && qTitle.innerText && qTitle.innerText.trim()) return qTitle.innerText.trim();
                  const aria = (el.getAttribute('aria-label') || '').trim();
                  if (aria) return aria;
                  const lblId = el.getAttribute('aria-labelledby');
                  if (lblId) {
                    const t = document.getElementById(lblId);
                    if (t && t.innerText.trim()) return t.innerText.trim();
                  }
                  const prev = el.previousElementSibling;
                  if (prev && prev.innerText && prev.innerText.trim().length > 4) return prev.innerText.trim();
                  const pe = el.closest('[class*="fieldEntry"], .ashby-application-form-field-entry');
                  const pel = pe ? pe.querySelector('label') : null;
                  if (pel && pel.innerText && pel.innerText.trim()) return pel.innerText.trim();
                  return '';
                }"""
            )
            or ""
        ).strip()
        if not q_text or q_text.lower() in {"yes", "no", "annually", "yearly", "hourly", "monthly"}:
            continue
        # Ashby/Greenhouse group questions often keep the actual consent/agreement prompt
        # in a sibling description element ("Data Consent" + "Do you agree to allow ...").
        try:
            _descr = str(grp.evaluate("""el => {
                const d = el.querySelector('[class*="description"], [class*="Description"], .description, small, p');
                return d ? (d.innerText || '').trim() : '';
            }""") or "").strip()
            if _descr and _descr.lower() not in q_text.lower():
                q_text = (q_text + " — " + _descr)[:500]
        except Exception:
            pass
        ans = resolve_field_answer(q_text, answer_bank, profile, company=company, job_title=job_title)
        if ans:
            ans_low = ans.strip().lower()
            targets = [ans_low]
            fw = re.split(r"[\s,—-]+", ans_low)[0] if ans_low else ""
            if fw and fw not in targets:
                targets.append(fw)
            if fw == "yes":
                targets.extend(["i agree", "agree", "acknowledge", "consent"])
            elif fw == "no":
                targets.extend(["do not", "decline", "prefer not", "i am not", "not a protected"])
            clicked = bool(
                grp.evaluate(
                    """(el, targets) => {
                      const esc = (s) => s.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
                      const hit = (txt) => txt && targets.some(t => {
                        if (t === 'male') return /\\b(male|man)\\b/i.test(txt);
                        if (txt === t || txt.startsWith(t + ' ')) return true;
                        if (t.length <= 4) return new RegExp('\\\\b' + esc(t) + '\\\\b', 'i').test(txt);
                        return txt.includes(t);
                      });
                      for (const r of el.querySelectorAll('[role="radio"], input[type="radio"]')) {
                        const lid = r.getAttribute('aria-labelledby');
                        const le = lid ? document.getElementById(lid) : null;
                        const forEl = r.id ? document.querySelector(`label[for="${CSS.escape(r.id)}"]`) : null;
                        const wrap = r.closest('div')?.parentElement;
                        const singleWrap = (wrap && wrap.querySelectorAll('[role="radio"], input[type="radio"]').length === 1) ? wrap : null;
                        const txt = (le?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.closest('label')?.innerText || singleWrap?.innerText || '').trim().toLowerCase();
                        if (hit(txt)) {
                          r.click();
                          if (r.tagName === 'INPUT' && !r.checked) {
                            (forEl || r.closest('label') || r.parentElement)?.click();
                          }
                          return true;
                        }
                      }
                      for (const l of el.querySelectorAll('label')) {
                        if (hit((l.innerText || '').trim().toLowerCase())) { l.click(); return true; }
                      }
                      return false;
                    }""",
                    targets,
                )
            )
            if clicked:
                filled += 1
                continue
        # Fallback for a required-ish radio group whose question the bank does not cover:
        # answer binary/consent groups via _guess_binary_answer, or take a neutral option.
        try:
            _ropts_fb = grp.evaluate(
                """el => [...el.querySelectorAll('[role="radio"], input[type="radio"]')].map(r => {
                    const lid = r.getAttribute('aria-labelledby');
                    const le = lid ? document.getElementById(lid) : null;
                    const forEl = r.id ? document.querySelector(`label[for="${r.id}"]`) : null;
                    return (le?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.closest('label')?.innerText || '').trim();
                }).filter(Boolean).slice(0, 20)"""
            ) or []
        except Exception:
            _ropts_fb = []
        _fb_txt = _fallback_option_text([str(x) for x in _ropts_fb], q_text, profile)
        _fb_clicked = False
        if _fb_txt:
            try:
                _fb_clicked = bool(
                    grp.evaluate(
                        """(el, target) => {
                          const t = (target || '').trim().toLowerCase();
                          const txtOf = (r) => {
                            const lid = r.getAttribute('aria-labelledby');
                            const le = lid ? document.getElementById(lid) : null;
                            const forEl = r.id ? document.querySelector(`label[for="${r.id}"]`) : null;
                            return (le?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.closest('label')?.innerText || '').trim().toLowerCase();
                          };
                          for (const r of el.querySelectorAll('input[type="radio"], [role="radio"]')) {
                            if (txtOf(r) === t) { r.click(); return true; }
                          }
                          for (const l of el.querySelectorAll('label')) {
                            if ((l.innerText || '').trim().toLowerCase() === t) { l.click(); return true; }
                          }
                          return false;
                        }""",
                        _fb_txt,
                    )
                )
            except Exception:
                _fb_clicked = False
        if _fb_clicked:
            filled += 1
            logger.info("[fallback-radio] %r -> %r", q_text[:80], (_fb_txt or "")[:50])
            continue
        record_unknown(q_text, answer_bank, path=answers_path)
        if require_all_required:
            _ropts = []
            try:
                _ropts = grp.evaluate(
                    """el => [...el.querySelectorAll('[role="radio"], input[type="radio"]')].map(r => {
                        const lid = r.getAttribute('aria-labelledby');
                        const le = lid ? document.getElementById(lid) : null;
                        const forEl = r.id ? document.querySelector(`label[for="${r.id}"]`) : null;
                        return (le?.innerText || forEl?.innerText || r.getAttribute('aria-label') || r.closest('label')?.innerText || '').trim();
                    }).filter(Boolean).slice(0, 10)"""
                )
            except Exception:
                pass
            logger.debug("[DBG radio] q=%r ans=%r options=%r", q_text, ans, _ropts)
            return False, filled, f"unanswered_required_question: {q_text}"

    # 5b. Ashby / React Yes-No toggle button groups inside [class*="fieldEntry"]
    entries = root.locator('[class*="fieldEntry"]:visible, .ashby-application-form-field-entry:visible')
    for idx in range(entries.count()):
        if idx >= entries.count():
            break
        entry = entries.nth(idx)
        yes_btn = entry.locator('button:text-is("Yes")').first
        no_btn = entry.locator('button:text-is("No")').first
        if not (yes_btn.count() and no_btn.count() and yes_btn.is_visible()):
            continue
        q_lbl = ""
        try:
            q_lbl = str(
                entry.evaluate(
                    """el => {
                      const l = el.querySelector('label');
                      return l ? (l.innerText || '').trim() : '';
                    }"""
                )
                or ""
            ).strip()
        except Exception:
            pass
        if not q_lbl:
            continue
        ans = resolve_field_answer(q_lbl, answer_bank, profile, company=company, job_title=job_title)
        if ans:
            fw = re.split(r"[\s,—-]+", ans.strip().lower())[0]
            try:
                if fw == "yes":
                    yes_btn.click(timeout=1500)
                    filled += 1
                    continue
                if fw == "no":
                    no_btn.click(timeout=1500)
                    filled += 1
                    continue
            except Exception:
                pass
        else:
            record_unknown(q_lbl, answer_bank, path=answers_path)
        # Fallback for a required Ashby-style Yes/No toggle whose wording the bank missed.
        try:
            _g = _guess_binary_answer(q_lbl, profile)
            if _g is None:
                continue
            _btn = yes_btn if _g == "Yes" else no_btn
            if _btn.count() and _btn.is_visible() and _btn.get_attribute("aria-pressed") != "true":
                _btn.click(timeout=1500)
                filled += 1
                logger.info("[fallback-toggle] %r -> %s", q_lbl[:80], _g)
        except Exception:
            pass

    # 5c. Multi-checkbox <fieldset> question groups (e.g., Greenhouse AI opt-out / contact preference groups)
    cb_groups = root.locator("fieldset:visible")
    for idx in range(cb_groups.count()):
        if idx >= cb_groups.count():
            break
        grp = cb_groups.nth(idx)
        cboxes = grp.locator('input[type="checkbox"]')
        if cboxes.count() < 2:
            continue
        already_checked = bool(grp.evaluate("el => [...el.querySelectorAll('input[type=\"checkbox\"]')].some(i => i.checked)"))
        if already_checked:
            continue
        q_lbl = str(
            grp.evaluate("el => (el.querySelector('legend')?.innerText || el.querySelector('label')?.innerText || '').trim()") or ""
        ).strip()
        if not q_lbl:
            continue
        is_req_grp = bool(
            grp.evaluate(
                """el => {
                  const l = el.querySelector('label, legend');
                  const cls = l ? (l.className || '') : '';
                  const txt = (l && l.innerText) ? l.innerText.trim() : '';
                  const tail = txt.trim().slice(-1);
                  return /required/i.test(cls) || tail === '*' || tail === String.fromCharCode(10033) || el.getAttribute('aria-required') === 'true';
                }"""
            )
        )
        ans = resolve_field_answer(q_lbl, answer_bank, profile, company=company, job_title=job_title)
        try:
            items = grp.evaluate(
                """el => [...el.querySelectorAll('input[type="checkbox"]')].map((b, i) => {
                    const l = (b.id ? document.querySelector(`label[for="${b.id}"]`) : null)
                        || (b.closest('label')) || b.parentElement || b;
                    return {i, label: (l.innerText || '').replace(/\\s+/g, ' ').trim()};
                })"""
            ) or []
        except Exception:
            items = []
        chosen: list[int] = []
        if ans:
            chunks = [c.strip().lower() for c in re.split(r"\|\||;", str(ans)) if c.strip()]
            for chunk in chunks:
                hit = None
                for it in items:
                    lbl = str(it.get("label") or "").lower()
                    if lbl and (lbl == chunk or chunk in lbl or lbl in chunk):
                        hit = int(it["i"])
                        break
                if hit is None:
                    atoks = {w for w in re.findall(r"[a-z0-9]+", chunk) if len(w) > 3}
                    best: tuple[int, int | None] = (-1, None)
                    for it in items:
                        ltoks = {w for w in re.findall(r"[a-z0-9]+", str(it.get("label") or "").lower()) if len(w) > 3}
                        score = len(atoks & ltoks)
                        if score > best[0]:
                            best = (score, int(it["i"]))
                    if best[0] >= 1 and best[1] is not None:
                        hit = best[1]
                if hit is not None and hit not in chosen:
                    chosen.append(hit)
        if not chosen and is_req_grp and items:
            if re.search(r"acknowledge|agree to the following|i agree|consent|terms of service|privacy|certify|confirm that", q_lbl, re.I):
                chosen = [int(it["i"]) for it in items]
                logger.info("[fallback-checkbox] %r -> all options (consent/acknowledgement)", q_lbl[:70])
            else:
                chosen = [int(items[0]["i"])]
                logger.info("[fallback-checkbox] %r -> first option", q_lbl[:70])
        if chosen:
            try:
                grp.evaluate(
                    """(el, idxs) => {
                        const boxes = [...el.querySelectorAll('input[type="checkbox"]')];
                        for (const i of idxs) { const b = boxes[i]; if (b && !b.checked) b.click(); }
                    }""",
                    chosen,
                )
                filled += len(chosen)
                continue
            except Exception:
                pass
        if ans or is_req_grp:
            record_unknown(q_lbl, answer_bank, path=answers_path)

    # 6. Standalone affirmation / consent checkboxes (skip checkbox fieldsets already handled cleanly in 5c)
    boxes = root.locator('input[type="checkbox"]:visible')
    for idx in range(boxes.count()):
        if idx >= boxes.count():
            break
        cb = boxes.nth(idx)
        if cb.is_checked():
            continue
        in_multi_fieldset = False
        try:
            in_multi_fieldset = bool(
                cb.evaluate("el => { const fs = el.closest('fieldset'); return !!(fs && fs.querySelectorAll('input[type=\"checkbox\"]').length >= 2); }")
            )
        except Exception:
            pass
        if in_multi_fieldset:
            continue
        lbl = extract_field_label(root, cb).lower()
        req = cb.get_attribute("required") is not None or cb.get_attribute("aria-required") == "true"
        if req or any(k in lbl for k in ("agree", "certify", "affirm", "acknowledge", "confirm", "understand", "truthful", "consent", "allow")):
            try:
                cb.check(force=True)
                filled += 1
            except Exception:
                pass

    return True, filled, ""


def find_visible_submit_button(root: Page | FrameLocator | Locator, selectors: tuple[str, ...]) -> Locator | None:
    """Search selectors in priority order and return the first visible submit button."""
    for sel in selectors:
        try:
            group = root.locator(sel)
            cnt = group.count()
            for idx in range(cnt):
                cand = group.nth(idx)
                if cand.is_visible():
                    return cand
        except Exception:
            continue
    return None

