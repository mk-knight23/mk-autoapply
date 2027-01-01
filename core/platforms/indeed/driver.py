"""Indeed split-pane search & SmartApply (Easily Apply) Playwright driver."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse

from playwright.sync_api import Error as PlaywrightError, FrameLocator, Locator, Page

from core.common.lifecycle import paused_before_submit
from core.common import evidence
from core.common.answers import record_unknown
from core.common.company_guard import claim_for_application as company_claim, guard_reason as company_guard_reason
from core.common.cover_letters import generate as generate_cover_letter
from core.common.form_filler import _option_matches, is_expired_posting, resolve_field_answer
from core.common.lifecycle import (
    SubmissionBaseline,
    capture_submission_baseline,
    extract_visible_validation_error,
    resolve_submission_tab,
)
from core.common.logger import get_logger
from core.common.overlays import dismiss_cookie_consent
from core.common.resumes import select_resume_for_job
from core.common.tab_registration import (
    adopt_new_pages,
    new_driver_tab,
    release_driver_page,
    tab_id_for_page,
)

logger = get_logger(__name__)

_PROFILE_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "firstName": ("first name", "given name", "fname", "first_name"),
    "lastName": ("last name", "family name", "lname", "surname", "last_name"),
    "fullName": ("full name", "your name", "applicant name"),
    "email": ("email", "e-mail"),
    "phone": ("phone", "mobile", "telephone", "cell"),
    "city": ("city", "town", "locality"),
    "country": ("country", "nation"),
    "currentCompany": ("current company", "employer", "most recent company"),
    "currentTitle": ("current title", "job title", "most recent title"),
    "linkedin": ("linkedin",),
    "github": ("github",),
    "website": ("website", "portfolio", "personal url"),
}

_BLOCK_MARKERS = (
    "just a moment",
    "verify you are human",
    "additional verification required",
    "checking your browser before accessing",
    "unusual traffic from your computer",
    "cf-turnstile",
)

_SKIP_INPUT_LABELS = {"clear", "clear input", "search", "close"}


def extract_job_id_from_url(url: str) -> str | None:
    """Extract a stable Indeed job key (jk/vjk) from a listing URL."""
    match = re.search(r"(?:vjk=|jk=|/rc/clk\?[^#]*?jk=)([A-Za-z0-9_-]{8,32})", url or "")
    if match:
        return match.group(1)
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", url or "").strip("_")
    return cleaned[-32:] if cleaned else None


def _job_dedupe_key(title: str, company: str) -> str:
    """Return deterministic SHA-1 dedupe key for normalized title|company."""
    norm_t = re.sub(r"\s+", " ", (title or "").strip().lower())
    norm_c = re.sub(r"\s+", " ", (company or "").strip().lower())
    return "id_dedupe:" + hashlib.sha1(f"{norm_t}|{norm_c}".encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def build_search_url(
    keywords: str = "AI Engineer",
    location: str = "Remote",
    page_num: int = 1,
    easily_apply_only: bool = True,
    fromage: int | None = None,
    base_url: str = "https://www.indeed.com",
) -> str:
    """Build an Indeed job search URL using q, l, start (offset=(page-1)*10), and optional sc/fromage."""
    root = base_url.rstrip("/")
    query: dict[str, str] = {"q": keywords.strip() or "AI Engineer"}
    loc = (location or "").strip()
    if loc:
        query["l"] = loc
    if easily_apply_only:
        query["sc"] = "0kf:attr(DSQF7);"
    if fromage and int(fromage) > 0:
        query["fromage"] = str(int(fromage))
    offset = (max(1, int(page_num)) - 1) * 10
    if offset > 0:
        query["start"] = str(offset)
    return f"{root}/jobs?{urlencode(query)}"


def is_blocked(page: Page) -> bool:
    """Return True if Indeed renders a visible Cloudflare, hCaptcha, or human-verification block."""
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    if any(marker in title for marker in _BLOCK_MARKERS):
        return True
    try:
        visible = (page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText.slice(0, 3000) : ''") or "").lower()
    except Exception:
        visible = ""
    if any(marker in visible for marker in _BLOCK_MARKERS):
        return True
    try:
        # Ignore background size=invisible reCAPTCHA badges; flag only visible Turnstile/hCaptcha challenges
        vis_challenges = page.locator(
            'iframe[src*="challenges.cloudflare.com"]:visible, iframe[src*="hcaptcha.com/captcha"]:visible, [class*="cf-turnstile"]:visible'
        ).count()
        if vis_challenges > 0:
            return True
    except Exception:
        pass
    return False


is_cloudflare_challenge = is_blocked


def is_logged_in(page: Page) -> bool:
    """Return True when the Indeed header does not show a guest Sign in prompt."""
    try:
        url = (page.url or "").lower()
        if "secure.indeed.com/auth" in url:
            return False
        state = page.evaluate(
            """() => {
              const hasMenu = !!document.querySelector('[data-gnav-element-name="AccountMenu"], a[href*="/account/view"], button[aria-label*="Account"]');
              const signLinks = [...document.querySelectorAll('a')].filter(a => {
                const t = (a.innerText || '').trim().toLowerCase();
                const href = (a.getAttribute('href') || '').toLowerCase();
                return t === 'sign in' && href.includes('auth');
              }).length;
              return { hasMenu, signLinks };
            }"""
        )
        if state.get("hasMenu"):
            return True
        return int(state.get("signLinks", 1)) == 0
    except Exception:
        return False


def _matches_ai_title(title: str, keywords: list[str] | None) -> bool:
    """Return True when no title filter is configured or title matches at least one AI keyword."""
    if not keywords:
        return True
    pattern = r"\b(?:" + "|".join(re.escape(k.strip()) for k in keywords if k and k.strip()) + r")\b"
    if pattern == r"\b(?:)\b":
        return True
    return bool(re.search(pattern, title or "", re.I))


def _match_profile(label_text: str, profile: dict[str, Any]) -> str | None:
    lowered = label_text.lower()
    for key, keywords in _PROFILE_FIELD_MAP.items():
        if any(kw in lowered for kw in keywords):
            val = str(profile.get(key) or "").strip()
            if val:
                return val
    return None


def _is_legal_question(question: str) -> bool:
    """True when the prompt asks about legal work authorization, citizenship, or sponsorship."""
    low = (question or "").lower()
    return any(marker in low for marker in _AUTH_MARKERS) or any(
        word in low for word in ("sponsor", "citizen", "permanent resident", "work permit", "work visa")
    )


def _explicit_legal_answer(question: str, answer_bank: dict[str, str]) -> str | None:
    """Return an explicit exact-key match from ``answer_bank`` for legal questions; never guess."""
    def normalize(value: str) -> str:
        return " ".join(value.casefold().strip().rstrip("*").split())

    target = normalize(question)
    for key, value in answer_bank.items():
        if isinstance(key, str) and normalize(key) == target and isinstance(value, str) and value.strip():
            return value.strip()
    return None


def pick_option_text(options: list[str], answer: str) -> str | None:
    """Return the option label whose text best matches ``answer``.

    Uses the shared semantic option matcher (``core.common.form_filler._option_matches``)
    so Indeed SmartApply selects and radio groups honour the same rules as the ATS
    drivers: exact text first, then semantic matches (Yes/No, degree, salary ranges,
    relocation, sponsorship wording).
    """
    ans_low = (answer or "").strip().lower()
    if not ans_low:
        return None
    cleaned = [(o or "").strip() for o in options if (o or "").strip()]
    for opt in cleaned:
        if opt.lower() == ans_low:
            return opt
    if ans_low in ("yes", "no"):
        # A yes/no answer must respect the option's leading token: "Yes, I am authorized
        # without sponsorship" is a Yes option — never a No option just because it
        # contains the word "sponsorship".
        for opt in cleaned:
            low = opt.lower()
            if re.match(rf"^{ans_low}\b", low):
                return opt
        for opt in cleaned:
            if _option_matches(opt.lower(), ans_low):
                return opt
        return None
    for opt in cleaned:
        if _option_matches(opt.lower(), ans_low):
            return opt
    return None


def _essay_fallback(label_text: str, company: str = "", job_title: str = "") -> str | None:
    low = label_text.lower()
    if any(
        kw in low
        for kw in (
            "describe",
            "why are you interested",
            "why do you want",
            "good candidate",
            "makes you a",
            "explain your experience",
            "tell us about",
            "cover letter",
            "why you",
        )
    ):
        return generate_cover_letter(company=company or "your team", role=job_title or "AI Engineer")
    return None


def _resolve_apply_root(page: Page) -> Page | FrameLocator:
    """Return the innermost SmartApply iframe FrameLocator if embedded, else ``page``."""
    try:
        frame_sel = (
            'iframe[src*="smartapply"], iframe[id*="indeed-apply-widget"], '
            'iframe[id^="indeedapply-modal-preload"]'
        )
        if page.locator(frame_sel).count() > 0:
            outer = page.frame_locator(frame_sel).first
            try:
                inner_sel = 'iframe[title*="application" i], iframe[src*="smartapply"]'
                if outer.locator(inner_sel).count() > 0:
                    return outer.frame_locator(inner_sel).first
            except Exception:
                pass
            return outer
    except Exception:
        pass
    return page


def _extract_field_label(root: Page | FrameLocator, field: Locator) -> str:
    """Extract readable question label cleanly while ignoring helper button text like Clear input."""
    fid = field.get_attribute("id") or ""
    candidates: list[str] = []
    if fid:
        try:
            lbl = root.locator(f'label[for="{fid}"]')
            if lbl.count() > 0:
                candidates.append((lbl.first.inner_text() or "").strip())
        except Exception:
            pass
    for attr in ("aria-label", "placeholder", "name"):
        val = (field.get_attribute(attr) or "").strip()
        if val:
            candidates.append(val)
    for cand in candidates:
        low = cand.lower().strip()
        if low and low not in _SKIP_INPUT_LABELS and not low.startswith("clear "):
            return cand
    return ""


def _local_phone_digits(phone: str, prefix: str) -> str:
    """Strip the dial code prefix when the phone country dropdown already supplies it."""
    clean = _sanitize_phone(phone)
    if prefix and clean.startswith(prefix):
        return clean[len(prefix):]
    return clean


def _dial_prefix_for(phone: str) -> str:
    """Return the matching E.164 prefix (+1, +91, +971, ...) for a phone number."""
    clean = _sanitize_phone(phone)
    for prefix in sorted(PHONE_COUNTRY_BY_PREFIX, key=len, reverse=True):
        if clean.startswith(prefix):
            return prefix
    return ""


def _value_for_named_field(
    name: str,
    profile: dict[str, Any],
    answer_bank: dict[str, str] | None = None,
    strip_dial_prefix: str = "",
) -> str:
    """Map Indeed's `name` attributes to profile values.

    SmartApply inputs carry stable names (`names-first-name`, `phone`) but often no
    associated <label>, so label-based resolution silently skips them and the step
    never validates. Name-based resolution is deterministic and cheap.
    """
    n = (name or "").strip().lower()
    if not n:
        return ""
    if "first" in n and "name" in n:
        return str(profile.get("firstName") or "")
    if "last" in n and "name" in n:
        return str(profile.get("lastName") or "")
    if "middle" in n:
        return ""
    if "phone" in n:
        raw = str(profile.get("phone") or "")
        if not raw:
            return ""
        return _local_phone_digits(raw, strip_dial_prefix) if strip_dial_prefix else _sanitize_phone(raw)
    if "email" in n:
        return str(profile.get("email") or "")
    if n in ("city", "location", "location-locality") or "city" in n or "locality" in n:
        city = str(profile.get("city") or "").strip()
        if city and city.lower() != "remote":
            return city
        if answer_bank:
            for key in ("Current location", "City", "City*"):
                cand = str(answer_bank.get(key) or "").strip()
                if cand:
                    return cand
        return city
    if "postal" in n or "zip" in n:
        return str(profile.get("postalCode") or profile.get("zip") or "").strip()
    if "address" in n or "street" in n:
        return str(profile.get("address") or "").strip()
    return ""


PHONE_COUNTRY_BY_PREFIX: dict[str, str] = {
    "+971": "United Arab Emirates",
    "+91": "India",
    "+44": "United Kingdom",
    "+1": "United States",
    "+61": "Australia",
    "+65": "Singapore",
    "+49": "Germany",
    "+33": "France",
    "+353": "Ireland",
    "+64": "New Zealand",
    "+92": "Pakistan",
    "+880": "Bangladesh",
    "+94": "Sri Lanka",
    "+977": "Nepal",
}


def _sanitize_phone(value: Any) -> str:
    """One dialable number: first segment only, digits and a leading +.

    Indeed pre-fills this field and React appends on repeated fill(), which produced
    '+91 …, +971 …, +1 …' and froze the contact module at 13-14% with
    'Add a valid phone number to continue'.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    first = text.split(",")[0].split(";")[0].strip()
    cleaned = re.sub(r"[^\d+]", "", first)
    if cleaned.count("+") > 1:
        cleaned = "+" + cleaned.replace("+", "")
    return cleaned


def _phone_country_for(phone: str) -> str:
    """Longest-prefix match so +971 wins over +97 and +1 does not shadow +971."""
    clean = _sanitize_phone(phone)
    for prefix in sorted(PHONE_COUNTRY_BY_PREFIX, key=len, reverse=True):
        if clean.startswith(prefix):
            return PHONE_COUNTRY_BY_PREFIX[prefix]
    return ""


def _replace_value(field: Locator, value: str) -> bool:
    """Replace a React-controlled input instead of appending to it."""
    try:
        if (field.input_value() or "").strip() == value.strip():
            return True
        field.click(timeout=2000)
        field.press("ControlOrMeta+a")
        field.press("Backspace")
        field.fill(value)
        return True
    except Exception:
        return False


def _ensure_phone_country(page: Page, root: Page | FrameLocator, profile: dict[str, Any]) -> str:
    """Point the dial-code selector at the number's own country.

    Returns the matched E.164 calling prefix (e.g. ``"+1"`` or ``"+91"``) when the
    dropdown holds that prefix so the caller can pass local digits without
    duplicating the country code inside masked ``<input name="phone">`` fields.
    """
    raw_phone = str(profile.get("phone") or "")
    target_country = _phone_country_for(raw_phone)
    dial_prefix = _dial_prefix_for(raw_phone)
    if not target_country:
        return ""
    try:
        combos = root.locator(
            '[role="combobox"], button[aria-haspopup="listbox"], button[aria-label*="country" i]'
        )
        for i in range(min(combos.count(), 12)):
            combo = combos.nth(i)
            if not combo.is_visible():
                continue
            current = (combo.inner_text() or "").strip()
            aria = (combo.get_attribute("aria-label") or "").strip()
            combined = f"{current} {aria}".strip()
            if not re.search(r"\+\d", combined):
                continue
            if _phone_country_for(current) == target_country or (
                target_country.lower() in combined.lower() and dial_prefix in combined
            ):
                return dial_prefix
            combo.scroll_into_view_if_needed(timeout=1500)
            combo.click(timeout=3000)
            page.wait_for_timeout(500)
            opts = page.locator('[role="option"]:visible')
            if opts.count() == 0:
                try:
                    combo.fill(target_country)
                except Exception:
                    page.keyboard.type(target_country, delay=25)
                page.wait_for_timeout(700)
                opts = page.locator('[role="option"]:visible')
            for oi in range(min(opts.count(), 400)):
                text = (opts.nth(oi).inner_text() or "").strip()
                if target_country.lower() in text.lower():
                    opts.nth(oi).click(timeout=2500)
                    page.wait_for_timeout(500)
                    return dial_prefix
            page.keyboard.press("Escape")
    except Exception:
        return ""
    return ""


def _fill_smartapply_step(
    root: Page | FrameLocator,
    page: Page,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None,
    job_title: str = "",
    company: str = "",
    never_skip: bool = False,
    listing_url: str = "",
) -> tuple[bool, str]:
    """Fill visible resume, input, select, radio, and checkbox controls on one SmartApply step."""
    # 1. File upload or saved resume radio selection
    file_inputs = root.locator('input[type="file"]')
    resume_path = select_resume_for_job(job_title, profile)
    for idx in range(file_inputs.count()):
        fi = file_inputs.nth(idx)
        if resume_path and Path(resume_path).exists():
            try:
                fi.set_input_files(str(Path(resume_path).resolve()))
            except (PlaywrightError, OSError) as exc:
                logger.warning("Indeed resume upload failed (%s)", type(exc).__name__)
                if fi.get_attribute("required") is not None:
                    return False, "resume_upload_failed"
        elif fi.get_attribute("required") is not None:
            return False, "manual_upload_required"

    # Prefer saved resume option radio card if no radio is checked yet
    resume_radios = root.locator('input[type="radio"][name*="resume" i], [data-testid*="resume"] input[type="radio"]')
    if resume_radios.count() > 0:
        checked = any(resume_radios.nth(i).is_checked() for i in range(resume_radios.count()))
        if not checked:
            try:
                resume_radios.first.click(timeout=2500)
            except Exception:
                pass

    # Align the dial-code selector with the number itself before validation runs.
    matched_prefix = _ensure_phone_country(page, root, profile)

    # On SmartApply profile-location, align Country with profile country before filling city/zip.
    on_profile_location = False
    try:
        cur_u = (page.url or "").lower()
        body_probe = (page.evaluate("() => document.body ? document.body.innerText.slice(0, 600) : ''") or "").lower()
        on_profile_location = "/profile-location" in cur_u or "add your location" in body_probe
        target_country_name = str(profile.get("country") or "").strip()
        if on_profile_location and target_country_name and target_country_name.lower() not in body_probe:
            chg = root.locator('button:has-text("Change"), a:has-text("Change")').first
            if chg.count() > 0 and chg.is_visible():
                chg.click(timeout=2500)
                page.wait_for_timeout(500)
                sel_c = root.locator("select").first
                if sel_c.count() > 0 and sel_c.is_visible():
                    try:
                        sel_c.select_option(label=target_country_name)
                    except Exception:
                        pass
    except Exception:
        pass

    # 2. Text / numeric / date / textarea inputs
    inputs = root.locator(
        'input[type="text"], input[type="email"], input[type="tel"], input[type="number"], input[type="date"], textarea'
    )
    for idx in range(inputs.count()):
        field = inputs.nth(idx)
        if not field.is_visible():
            continue
        name_attr = field.get_attribute("name") or ""
        current_value = (field.input_value() or "").strip()
        label_text = _extract_field_label(root, field)
        if label_text and _is_legal_question(label_text):
            val = _explicit_legal_answer(label_text, answer_bank)
            if val is None:
                record_unknown(label_text, answer_bank, path=answers_path)
                return False, f"unanswered_required_question: {label_text}"
            _replace_value(field, val)
            continue
        named_val = _value_for_named_field(
            name_attr,
            profile,
            answer_bank=answer_bank,
            strip_dial_prefix=matched_prefix,
        )
        if named_val:
            target_val = (
                named_val
                if matched_prefix and "phone" in name_attr.lower()
                else (_sanitize_phone(named_val) if "phone" in name_attr.lower() else str(named_val).strip())
            )
            _replace_value(field, target_val)
            continue
        if current_value:
            continue
        if not label_text:
            continue
        val = (
            resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title)
            or _match_profile(label_text, profile)
            or _essay_fallback(label_text, company=company, job_title=job_title)
        )
        if val is not None:
            field.fill(str(val))
        else:
            record_unknown(label_text, answer_bank, path=answers_path)
            if field.get_attribute("required") is not None or field.get_attribute("aria-required") == "true":
                if never_skip and field.evaluate("el => el.tagName === 'TEXTAREA' || el.type === 'text'"):
                    try:
                        field.fill("N/A")
                        if answers_path:
                            declined_path = Path(answers_path).parent / "declined_answers.log"
                            declined_path.parent.mkdir(parents=True, exist_ok=True)
                            with open(declined_path, "a", encoding="utf-8") as fh:
                                fh.write(f"{company} | {job_title} | {label_text[:120]}\n")
                        continue
                    except (PlaywrightError, OSError):
                        pass
                return False, f"unanswered_required_question: {label_text}"

    # 4. Custom comboboxes (SmartApply renders country/phone-code as listbox buttons,
    #    not <select>). Leave one empty and Continue silently refuses to advance.
    combos = root.locator('[role="combobox"], button[aria-haspopup="listbox"]')
    for idx in range(min(combos.count(), 12)):
        combo = combos.nth(idx)
        try:
            if not combo.is_visible():
                continue
            label = (_extract_field_label(root, combo) or combo.get_attribute("aria-label") or "")
            current = (combo.inner_text() or "").strip()
            blob = f"{label} {current}".lower()
            if "country" not in blob and "phone" not in blob:
                continue
            if current and "select" not in current.lower():
                continue
            desired = "United States" if str(profile.get("phone") or "").startswith("+1") else str(profile.get("country") or "")
            if not desired:
                continue
            combo.scroll_into_view_if_needed(timeout=2000)
            combo.click(timeout=3000, force=True)
            page.wait_for_timeout(600)
            opts = page.locator('[role="option"]:visible')
            for _ in range(4):
                if opts.count() > 0:
                    break
                page.wait_for_timeout(400)
                opts = page.locator('[role="option"]:visible')
            for oi in range(min(opts.count(), 300)):
                txt = (opts.nth(oi).inner_text() or "").strip()
                if txt.lower().startswith(desired.lower()):
                    opts.nth(oi).click(timeout=3000)
                    break
        except Exception:
            continue

    # 5. Native <select> elements
    selects = root.locator("select")
    for idx in range(selects.count()):
        sel = selects.nth(idx)
        if not sel.is_visible():
            continue
        label_text = _extract_field_label(root, sel)
        if not label_text:
            continue
        policy = _authorization_policy(label_text, page, profile, listing_url=listing_url)
        if policy == "No":
            return False, "ineligible_work_authorization"
        ans = (
            _explicit_legal_answer(label_text, answer_bank)
            if _is_legal_question(label_text)
            else (resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title) or _match_profile(label_text, profile))
        )
        if _is_legal_question(label_text) and not ans:
            record_unknown(label_text, answer_bank, path=answers_path)
            return False, f"unanswered_required_question: {label_text}"
        if policy == "Yes" and (not ans or str(ans).strip().lower() == "no"):
            ans = "Yes"
        if ans:
            try:
                opt_texts = [
                    (sel.locator("option").nth(j).inner_text() or "").strip()
                    for j in range(sel.locator("option").count())
                ]
            except Exception:
                opt_texts = []
            chosen_label = (
                _pick_protected_option(opt_texts, str(ans))
                if _is_legal_question(label_text)
                else pick_option_text(opt_texts, str(ans))
            )
            if _is_legal_question(label_text) and chosen_label is None:
                record_unknown(label_text, answer_bank, path=answers_path)
                return False, f"unanswered_required_question: {label_text}"
            try:
                sel.select_option(label=chosen_label or ans)
            except Exception:
                opts = sel.locator("option")
                chosen = False
                for j in range(opts.count()):
                    opt_txt = (opts.nth(j).inner_text() or "").strip()
                    if ans.lower() in opt_txt.lower():
                        sel.select_option(label=opt_txt)
                        chosen = True
                        break
                if not chosen and sel.get_attribute("required") is not None:
                    return False, f"unanswered_required_question: {label_text}"
        else:
            record_unknown(label_text, answer_bank, path=answers_path)
            if sel.get_attribute("required") is not None or sel.get_attribute("aria-required") == "true":
                return False, f"unanswered_required_question: {label_text}"

    # 4. Radio groups (fieldset and [role="radiogroup"])
    groups = root.locator('fieldset, [role="radiogroup"]')
    for idx in range(groups.count()):
        grp = groups.nth(idx)
        if not grp.is_visible():
            continue
        radios = grp.locator('input[type="radio"]')
        if radios.count() == 0:
            continue
        if any(radios.nth(i).is_checked() for i in range(radios.count())):
            continue
        group_name = (radios.nth(0).get_attribute("name") or "").lower()
        if group_name.endswith("-page") or group_name.endswith("_page"):
            continue
        legend = grp.locator("legend, [id*='question'], span, p").first
        q_text = (legend.inner_text() or "").strip() if legend.count() > 0 else ""
        if re.fullmatch(r"select an? page\.?", q_text.strip().lower()):
            continue
        if not q_text:
            q_text = (grp.get_attribute("aria-label") or "").strip()
        if not q_text:
            continue
        policy = _authorization_policy(q_text, page, profile, listing_url=listing_url)
        if policy == "No":
            # Truthful and ineligible: skip rather than submit a self-disqualifying claim.
            return False, "ineligible_work_authorization"
        ans = (
            _explicit_legal_answer(q_text, answer_bank)
            if _is_legal_question(q_text)
            else (resolve_field_answer(q_text, answer_bank, profile, company=company, job_title=job_title) or _match_profile(q_text, profile))
        )
        if policy == "Yes" and (not ans or str(ans).strip().lower() == "no"):
            ans = "Yes"
        elif _is_home_country_sponsorship_no(q_text, page, profile, listing_url=listing_url):
            if not ans or str(ans).strip().lower() == "yes":
                ans = "No"
        if ans:
            option_texts: list[str] = []
            clickers: list[Locator] = []
            for ri in range(radios.count()):
                r = radios.nth(ri)
                rid = r.get_attribute("id") or ""
                txt = ""
                lbl_loc: Locator | None = None
                if rid:
                    try:
                        cand = root.locator(f'label[for="{rid}"]')
                        if cand.count() > 0:
                            lbl_loc = cand.first
                            txt = (lbl_loc.inner_text() or "").strip()
                    except PlaywrightError:
                        lbl_loc = None
                if not txt:
                    txt = (r.get_attribute("aria-label") or "").strip()
                if not txt:
                    try:
                        txt = (r.evaluate(
                            "el => (el.closest('label') ? el.closest('label').innerText : (el.parentElement ? el.parentElement.innerText : '')) || ''"
                        ) or "").strip()
                    except PlaywrightError:
                        txt = ""
                option_texts.append(txt)
                clickers.append(lbl_loc if lbl_loc is not None else r)
            if _is_legal_question(q_text):
                chosen_opt = _pick_protected_option(option_texts, str(ans))
            else:
                chosen_opt = pick_option_text(option_texts, str(ans))
            if chosen_opt is not None:
                for oi, txt in enumerate(option_texts):
                    if txt == chosen_opt:
                        try:
                            clickers[oi].click(timeout=3000)
                        except Exception:
                            try:
                                radios.nth(oi).check(force=True)
                            except Exception:
                                pass
                        break
                continue
        record_unknown(q_text, answer_bank, path=answers_path)
        return False, f"unanswered_required_question: {q_text}"

    # 4b. Multi-select checkbox question fieldsets (e.g. compensation bands / skills)
    for idx in range(groups.count()):
        grp = groups.nth(idx)
        if not grp.is_visible():
            continue
        if grp.locator('input[type="radio"]').count() > 0:
            continue
        cboxes = grp.locator('input[type="checkbox"]')
        if cboxes.count() == 0:
            continue
        if any(cboxes.nth(i).is_checked() for i in range(cboxes.count())):
            continue
        legend = grp.locator("legend, [id*='question'], span, p").first
        q_text = (legend.inner_text() or "").strip() if legend.count() > 0 else ""
        if not q_text:
            q_text = (grp.get_attribute("aria-label") or "").strip()
        if not q_text:
            continue
        policy = _authorization_policy(q_text, page, profile, listing_url=listing_url)
        if policy == "No":
            return False, "ineligible_work_authorization"
        ans = (
            _explicit_legal_answer(q_text, answer_bank)
            if _is_legal_question(q_text)
            else (resolve_field_answer(q_text, answer_bank, profile, company=company, job_title=job_title) or _match_profile(q_text, profile))
        )
        if policy == "Yes" and (not ans or str(ans).strip().lower() == "no"):
            ans = "Yes"
        option_texts = []
        clickers = []
        for ci in range(cboxes.count()):
            cb = cboxes.nth(ci)
            cid = cb.get_attribute("id") or ""
            txt = ""
            lbl_loc = None
            if cid:
                try:
                    cand = root.locator(f'label[for="{cid}"]')
                    if cand.count() > 0:
                        lbl_loc = cand.first
                        txt = (lbl_loc.inner_text() or "").strip()
                except PlaywrightError:
                    lbl_loc = None
            if not txt:
                txt = (cb.get_attribute("aria-label") or "").strip()
            option_texts.append(txt)
            clickers.append(lbl_loc if lbl_loc is not None else cb)
        if ans:
            if _is_legal_question(q_text):
                chosen_opt = _pick_protected_option(option_texts, str(ans))
            else:
                chosen_opt = pick_option_text(option_texts, str(ans))
            if chosen_opt is not None:
                for oi, txt in enumerate(option_texts):
                    if txt == chosen_opt:
                        try:
                            clickers[oi].click(timeout=3000)
                        except Exception:
                            try:
                                cboxes.nth(oi).check(force=True)
                            except Exception:
                                pass
                        break
                continue
        grp_blob = (grp.inner_text() or "").lower()
        is_req = "*" in q_text or "required" in grp_blob or cboxes.nth(0).get_attribute("required") is not None
        if is_req:
            clean_q = q_text.replace("\nrequired", "").strip()
            record_unknown(clean_q, answer_bank, path=answers_path)
            return False, f"unanswered_required_question: {clean_q}"

    # 5. Required affirmation / consent checkboxes
    boxes = root.locator('input[type="checkbox"]:visible')
    for idx in range(boxes.count()):
        cb = boxes.nth(idx)
        if cb.is_checked():
            continue
        label_text = _extract_field_label(root, cb).lower()
        req = cb.get_attribute("required") is not None or cb.get_attribute("aria-required") == "true"
        if req or any(k in label_text for k in ("agree", "certify", "acknowledge", "understand", "consent", "confirm")):
            try:
                cb.check()
            except Exception:
                pass

    return True, ""


_COUNTRY_CODES = {
    "india": "IN", "united kingdom": "GB", "uk": "GB", "great britain": "GB",
    "united states": "US", "usa": "US", "canada": "CA", "australia": "AU",
    "ireland": "IE", "germany": "DE", "singapore": "SG", "united arab emirates": "AE",
    "uae": "AE", "new zealand": "NZ", "france": "FR",
}

_AUTH_MARKERS = (
    "authorized to work", "authorised to work", "right to work", "legally authorized",
    "legally authorised", "eligible to work", "work authorization", "work authorisation",
    "permission to work",
)


_TEXT_COUNTRY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bunited states\b|\bu\.s\.a?\b|\busa\b", re.I), "US"),
    (re.compile(r"\bunited kingdom\b|\bgreat britain\b|\bu\.k\.\b|\buk\b", re.I), "GB"),
    (re.compile(r"\bunited arab emirates\b|\buae\b", re.I), "AE"),
    (re.compile(r"\bnew zealand\b", re.I), "NZ"),
    (re.compile(r"\bindia\b", re.I), "IN"),
    (re.compile(r"\bcanada\b", re.I), "CA"),
    (re.compile(r"\baustralia\b", re.I), "AU"),
    (re.compile(r"\bireland\b", re.I), "IE"),
    (re.compile(r"\bgermany\b", re.I), "DE"),
    (re.compile(r"\bsingapore\b", re.I), "SG"),
    (re.compile(r"\bfrance\b", re.I), "FR"),
)


def _country_from_text(text: str) -> str:
    raw = text or ""
    for pat, cc in _TEXT_COUNTRY_PATTERNS:
        if pat.search(raw):
            return cc
    if re.search(r"\bin US\b", raw):
        return "US"
    return ""


def _job_country(
    page_url: str,
    listing_url: str = "",
    q_text: str = "",
    page_text: str = "",
) -> str:
    """Country of the market being applied to (question text > banner > listing host > page URL)."""
    from_q = _country_from_text(q_text)
    if from_q:
        return from_q
    banner_match = re.search(r"this job is located in ([^\n.]{2,40})", page_text or "", re.I)
    if banner_match:
        from_banner = _country_from_text(banner_match.group(1))
        if from_banner:
            return from_banner
    for url_cand in (listing_url, page_url):
        host = (url_cand or "").lower()
        for frag, cc in (
            ("in.indeed", "IN"), ("uk.indeed", "GB"), ("ca.indeed", "CA"), ("au.indeed", "AU"),
            ("de.indeed", "DE"), ("sg.indeed", "SG"), ("ae.indeed", "AE"), ("ie.indeed", "IE"),
            ("nz.indeed", "NZ"), ("fr.indeed", "FR"), ("www.indeed", "US"),
        ):
            if frag in host:
                return cc
    # Pingback co= query fallback only when host didn't resolve a market
    try:
        qs = parse_qs(urlparse(page_url or "").query)
        co = (qs.get("co") or [""])[0].strip().upper()
        if co in set(_COUNTRY_CODES.values()):
            return co
    except Exception:
        pass
    return ""


def _home_country(profile: dict[str, Any]) -> str:
    home = str(profile.get("country") or "").strip().lower()
    return _COUNTRY_CODES.get(home, home.upper()[:2] if home else "")


def _page_body_snippet(page: Page) -> str:
    try:
        val = page.evaluate("() => document.body ? document.body.innerText.slice(0, 1200) : ''")
        return val if isinstance(val, str) else ""
    except Exception:
        return ""


def _authorization_policy(
    q_text: str,
    page: Page,
    profile: dict[str, Any],
    listing_url: str = "",
) -> str | None:
    """Country alone does not establish work authorization or sponsorship status."""
    return None


def _is_home_country_sponsorship_no(
    q_text: str,
    page: Page,
    profile: dict[str, Any],
    listing_url: str = "",
) -> bool:
    """Never infer sponsorship needs from a country field."""
    return False


def _pick_protected_option(options: list[str], answer: str) -> str | None:
    """Require exact matching for answers that assert legal eligibility."""
    return next((opt for opt in options if (opt or "").strip().casefold() == answer.strip().casefold()), None)


def _pick_auth_option(options: list[str], policy: str) -> str | None:
    """Match only the explicit yes option; do not infer additional legal claims."""
    if policy != "Yes":
        return None
    return next((opt for opt in options if (opt or "").strip().casefold() == "yes"), None)


def _is_config_error(page: Page) -> bool:
    """True when SmartApply renders 'Something went wrong / unable to process the application'."""
    low = _page_body_snippet(page).lower()
    return "something went wrong" in low and (
        "unable to process the application" in low or "show configuration error" in low
    )


def cooldown_remaining(path: str | Path = "logs/indeed_cooldown.txt") -> int:
    """Return remaining seconds of an active Indeed rate-limit cooldown, or 0."""
    p = Path(path)
    if not p.exists():
        return 0
    try:
        until = float(p.read_text(encoding="utf-8").strip().splitlines()[0])
    except (OSError, ValueError, IndexError):
        return 0
    rem = int(until - time.time())
    return rem if rem > 0 else 0


def record_cooldown(path: str | Path = "logs/indeed_cooldown.txt", minutes: int = 10) -> None:
    """Persist an epoch timestamp marking when Indeed requests may resume."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"{time.time() + max(1, int(minutes)) * 60:.0f}\n", encoding="utf-8")


def _is_rate_limited(page: Page) -> bool:
    """True when Indeed (or a portal on its backend) is throttling this account.

    Measured as 'Too Many Requests - Indeed.com' with 'You have been rate limited' in the
    body. The wizard still renders its shell, so a driver that only looks for fields sees
    an empty form, fills nothing and reports modal_incomplete_after_submit — which reads
    as a broken selector and invites a pointless restart that extends the block.
    """
    try:
        title = (page.title() or "").lower()
        if "too many requests" in title:
            return True
        body = (page.evaluate(
            "() => document.body ? document.body.innerText.slice(0, 1200) : ''"
        ) or "").lower()
        return any(m in body for m in (
            "you have been rate limited",
            "exceeded the maximum number of requests",
            "you've exceeded the maximum number of requests",
        ))
    except Exception:
        return False


_ALREADY_APPLIED_MARKERS = (
    "you have already applied",
    "you've already applied",
    "already applied to this job",
    "already applied for this job",
    "application already submitted",
)

_CLOSED_POSTING_MARKERS = (
    "no longer accepting applications",
    "this job posting is no longer active",
    "this job posting is no longer accepting",
    "this job is no longer available",
    "this job has been closed",
    "this job posting has been closed",
    "this posting is no longer available",
    "position has been filled",
    "this job has been filled",
    "this job has expired",
    "job posting has expired",
    "the job you are looking for is no longer open",
)


def unavailable_posting_reason(page: Page) -> str:
    """Distinct skip reason for a dead or already-applied Indeed/offsite apply page.

    These used to fall through as the generic ``no_submit_button`` skip, which made a
    closed posting indistinguishable from a selector regression and kept the dead link
    in the retry pool. Same result shape, narrower reason (``expired_posting`` /
    ``already_applied``). Returns ``""`` for a healthy page.
    """
    try:
        if is_expired_posting(page):
            return "expired_posting"
    except Exception:
        pass
    try:
        body = (
            page.evaluate("() => document.body ? document.body.innerText.slice(0, 3000) : ''") or ""
        ).lower()
    except Exception:
        try:
            body = (page.locator("body").first.inner_text(timeout=2000) or "")[:3000].lower()
        except Exception:
            body = ""
    if not body:
        return ""
    if any(m in body for m in _ALREADY_APPLIED_MARKERS):
        return "already_applied"
    if any(m in body for m in _CLOSED_POSTING_MARKERS):
        return "expired_posting"
    return ""


def _already_applied(page: Page) -> bool:
    """True when Indeed reports this job as already applied to.

    SimplyHired's One Touch Apply frequently points at a vacancy this account already
    applied to through Indeed; the handoff lands on
    /indeedapply/applybyapplyablejobid and the page says "You've already applied".

    The body settles after navigation, so a single read straight after the handoff sees
    an empty document and returns False — which is why this was still being recorded as
    `modal_incomplete_after_submit`. Poll briefly.
    """
    markers = ("already applied", "you've already applied", "you have already applied")
    deadline = time.time() + 4.0
    while True:
        try:
            url = (page.url or "").lower()
            body = page.evaluate(
                "() => document.body ? document.body.innerText.slice(0, 2000) : ''"
            ) or ""
            low = body.lower()
            if any(m in low for m in markers):
                return True
            # The dedicated "already applied" route is unambiguous once it has painted.
            if "applybyapplyablejobid" in url and low.strip():
                return "already applied" in low or "return to job search" in low
            if low.strip() and "applybyapplyablejobid" not in url:
                return False
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        try:
            page.wait_for_timeout(400)
        except Exception:
            return False


def _owned_popup(candidate: Page, page: Page, preexisting_pages: set | None) -> bool:
    """True only if candidate is page itself or a new popup opened from page."""
    if candidate is page:
        return True
    if preexisting_pages is None or candidate in preexisting_pages:
        return False
    try:
        seen = set()
        current: Page | None = candidate
        while current and current not in seen:
            seen.add(current)
            current = current.opener()
            if current is page:
                return True
            if current in preexisting_pages:
                return False
    except Exception:
        return False
    return False


def _await_apply_tab(page: Page, timeout_s: float = 12.0, *, preexisting_pages: set | None = None) -> Page:
    """Return the tab that actually holds the SmartApply flow.

    Indeed opens the apply wizard in its own tab. Clicking through on the original page
    reloads the module, and the post-apply confirmation appears in the tab nobody is
    watching — measured cause of a successful submission being logged as a failure.
    """
    try:
        ctx = page.context
    except Exception:
        return page
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for candidate in ctx.pages:
            if not _owned_popup(candidate, page, preexisting_pages):
                continue
            url = (candidate.url or "").lower()
            if "smartapply.indeed.com" not in url and "indeedapply" not in url:
                continue
            try:
                if candidate.locator("form input, fieldset, [data-testid]").count() > 0:
                    return candidate
            except Exception:
                continue
        page.wait_for_timeout(400)
    return page


def _is_submitted_anywhere(page: Page, baseline: SubmissionBaseline | None = None, *, preexisting_pages: set | None = None) -> bool:
    """Check every tab for a confirmation, then the current page.

    The wizard can spawn a second tab, so scoping the check to one page object reports
    real submissions as unknown.
    """
    try:
        for candidate in page.context.pages:
            if not _owned_popup(candidate, page, preexisting_pages):
                continue
            if _is_submitted(candidate, baseline=baseline):
                return True
    except Exception:
        pass
    return _is_submitted(page, baseline=baseline)


def _is_submitted(page: Page, baseline: SubmissionBaseline | None = None) -> bool:
    """Return True when SmartApply shows the post-application confirmation screen."""
    try:
        cur_path = (page.url or "").split("?", 1)[0].lower()
        if "/post-apply" in cur_path or "application-submitted" in cur_path:
            if baseline is None or cur_path != baseline.old_path:
                return True
        txt = (page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText.slice(0, 2500) : ''") or "")
        confirm_rx = re.compile(
            r"(your application has been submitted|application submitted|application successfully submitted|"
            r"thanks? (?:you )?for applying|application received|you've applied to|you have applied to|"
            r"application sent(?: successfully)?)",
            re.I,
        )
        matches = {m.casefold() for m in confirm_rx.findall(txt)}
        if baseline is not None:
            return bool(matches - baseline.previous_matches)
        return bool(matches)
    except Exception:
        return False


def _wait_for_submission_confirmation(
    page: Page,
    baseline: "SubmissionBaseline | None" = None,
    preexisting_pages: set | None = None,
    *,
    timeout_s: float = 8.0,
) -> bool:
    """Poll briefly for SmartApply's confirmation screen (React transitions can lag).

    A single 2.5 s check reported real submissions as ``modal_incomplete_after_submit`` when
    the confirmation text rendered later; this bounded poll costs at most timeout_s and
    returns True as soon as any owned tab shows the confirmation.
    """

    deadline = time.time() + max(0.0, float(timeout_s))
    while True:
        if _is_submitted_anywhere(page, baseline=baseline, preexisting_pages=preexisting_pages):
            return True
        if time.time() >= deadline:
            return False
        try:
            page.wait_for_timeout(700)
        except Exception:
            return False


def _dismiss_portal_overlays(page: Page) -> None:
    """Clear cookie banners and empty <ifl-portal> elements that intercept card clicks."""
    dismiss_cookie_consent(page)
    try:
        page.evaluate(
            """() => {
              document.querySelectorAll('ifl-portal').forEach(p => {
                if (!(p.innerText || '').trim()) p.remove();
              });
            }"""
        )
    except Exception:
        pass


def apply_to_job(
    page: Page,
    target: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    max_steps: int = 15,
    job_title: str = "",
    company: str = "",
    assisted: bool = False,
    never_skip: bool = False,
    csv_path: str | Path = "applications.csv",
    listing_url: str = "",
    pre_submit_check: Callable[[], bool] | None = None,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Public entry point: run the application and release tab submission protection."""
    result = _apply_to_job_impl(
        page, target, answer_bank, profile=profile, send=send, answers_path=answers_path,
        max_steps=max_steps, job_title=job_title, company=company, assisted=assisted,
        never_skip=never_skip, csv_path=csv_path, listing_url=listing_url,
        pre_submit_check=pre_submit_check, **_kwargs,
    )
    try:
        resolve_submission_tab(page, status=str((result or {}).get("status") or ""),
                               reason=str((result or {}).get("reason") or ""))
    except Exception:  # noqa: BLE001
        pass
    return result


def _apply_to_job_impl(
    page: Page,
    target: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    max_steps: int = 15,
    job_title: str = "",
    company: str = "",
    assisted: bool = False,
    never_skip: bool = False,
    csv_path: str | Path = "applications.csv",
    listing_url: str = "",
    pre_submit_check: Callable[[], bool] | None = None,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Open an Indeed job or SmartApply URL and run dry-run or live multi-step submission."""
    prof = profile or {}
    job_id = extract_job_id_from_url(target) or extract_job_id_from_url(listing_url) or ""
    is_smartapply = "smartapply.indeed.com" in (target or "").lower()
    url = target if (target or "").startswith("http") else f"https://www.indeed.com/viewjob?jk={target}"
    market_url = listing_url or url

    _gate = company_guard_reason(company, csv_path, title=job_title, url=market_url)
    if _gate:
        return {"status": "skipped", "reason": _gate, "application_id": "", "url": market_url, "company": company}

    if not send:
        return {
            "status": "ready",
            "reason": "",
            "application_id": "",
            "url": market_url,
            "company": company,
            "payload": {"job_id": job_id, "title": job_title, "company": company, "url": market_url, "smartapply": is_smartapply},
        }

    known_pages = set(page.context.pages)
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1200)
    # SmartApply is a React SPA whose preflight-check or form controls mount after DOMContentLoaded.
    try:
        page.wait_for_selector(
            'input[name="names-first-name"], input[name*="first" i], form input, '
            'button:has-text("Continue"), button[data-testid*="submit-application"], '
            '[data-testid="viewjob-indeed-apply"], [data-testid="viewjob-apply"]',
            timeout=12000,
        )
    except Exception:
        pass
    page.wait_for_timeout(500)

    if is_blocked(page):
        return {"status": "skipped", "reason": "blocked_captcha", "url": page.url, "company": company}

    if "secure.indeed.com/auth" in (page.url or "").lower():
        return {"status": "skipped", "reason": "login_required", "url": page.url, "company": company}

    # If started on /viewjob, inspect apply trigger before stepping SmartApply
    if not is_smartapply:
        trigger_sel = (
            '[data-testid="viewjob-indeed-apply"], a:has-text("Apply with Indeed"), '
            'button:has-text("Apply with Indeed"):not([disabled]), button:has-text("Apply now"):not([disabled])'
        )
        # Regional hosts (e.g. in.indeed.com) can leave viewjob-indeed-apply-loading disabled; wait briefly then try www.
        if page.locator('[data-testid="viewjob-indeed-apply-loading"]').count() > 0:
            try:
                page.wait_for_selector(trigger_sel, timeout=2000)
            except Exception:
                pass
        if (
            page.locator(trigger_sel).count() == 0
            and page.locator('[data-testid="viewjob-apply"]').count() == 0
            and job_id
            and "www.indeed.com" not in (page.url or "").lower()
        ):
            page.goto(f"https://www.indeed.com/viewjob?jk={job_id}", wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector(f'{trigger_sel}, [data-testid="viewjob-apply"]', timeout=4000)
            except Exception:
                pass
        if page.locator(trigger_sel).count() == 0:
            ext = page.locator('[data-testid="viewjob-apply"]').first
            offsite_url = (ext.get_attribute("href") or "") if ext.count() > 0 else ""
            if offsite_url and "secure.indeed.com/auth" in offsite_url:
                return {"status": "skipped", "reason": "login_required", "url": market_url, "company": company}
            # Employer-site apply links feed the ATS overflow queue so the direct-company
            # workers can apply through the employer's ATS (Greenhouse/Lever/Ashby/...).
            if offsite_url and offsite_url.startswith("http"):
                try:
                    from core.platforms.ats.overflow import record_overflow_url

                    record_overflow_url("indeed", job_title, company, offsite_url)
                except Exception:
                    pass
            return {
                "status": "skipped",
                "reason": "unavailable_offsite_ats",
                "url": market_url,
                "company": company,
                "offsite_url": offsite_url,
            }
        trigger = page.locator(trigger_sel).first
        href = trigger.get_attribute("href") or ""
        if href and not href.startswith("#"):
            from urllib.parse import urljoin

            page.goto(urljoin(page.url or market_url, href), wait_until="domcontentloaded", timeout=30000)
        else:
            try:
                trigger.click(timeout=5000)
            except PlaywrightError:
                trigger.evaluate("el => el.click()")
        page.wait_for_timeout(1400)

    page = _await_apply_tab(page, preexisting_pages=known_pages)

    if is_blocked(page):
        return {"status": "skipped", "reason": "blocked_captcha", "url": page.url, "company": company}
    if "secure.indeed.com/auth" in (page.url or "").lower():
        return {"status": "skipped", "reason": "login_required", "url": page.url, "company": company}

    submit_clicked = False
    submit_baseline: SubmissionBaseline | None = None
    last_step_url = ""
    same_url_streak = 0
    submit_pages: set | None = None
    for _step in range(max_steps):
        try:
            # Success first: a confirmation page must never be read as "already applied".
            if submit_clicked and _is_submitted_anywhere(page, baseline=submit_baseline, preexisting_pages=submit_pages):
                evidence.save_submission_evidence(page, market_url, "indeed", "indeed_submitted")
                return {"status": "submitted", "reason": "", "application_id": job_id, "url": market_url, "company": company}
            if _already_applied(page):
                return {
                    "status": "skipped",
                    "reason": "already_applied",
                    "application_id": job_id,
                    "url": market_url,
                    "company": company,
                }
            if is_blocked(page):
                return {"status": "blocked", "reason": "blocked_captcha", "url": page.url, "company": company}
            if _is_rate_limited(page):
                return {"status": "blocked", "reason": "rate_limited", "url": page.url, "company": company}
            if _is_config_error(page):
                return {"status": "skipped", "reason": "indeed_configuration_error", "url": market_url, "company": company}

            root = _resolve_apply_root(page)
            ok, err_reason = _fill_smartapply_step(
                root=root,
                page=page,
                answer_bank=answer_bank,
                profile=prof,
                never_skip=never_skip,
                answers_path=answers_path,
                job_title=job_title,
                company=company,
                listing_url=market_url,
            )
            if not ok:
                return {"status": "skipped", "reason": err_reason, "url": market_url, "company": company}

            if assisted:
                return {
                    "status": "awaiting_submit",
                    "reason": "step_filled_hand_off",
                    "application_id": job_id,
                    "url": page.url,
                    "company": company,
                }

            submit_btn = root.locator(
                'button[data-testid*="submit-application"], button:has-text("Submit your application"), button:has-text("Submit application")'
            ).first
            if submit_btn.count() > 0 and submit_btn.is_visible():
                if pre_submit_check is not None:
                    try:
                        allowed = bool(pre_submit_check())
                    except Exception:
                        allowed = False
                    if not allowed:
                        return {
                            "status": "skipped",
                            "reason": "pre_submit_check_failed",
                            "url": page.url,
                            "company": company,
                        }
                dismiss_cookie_consent(page)
                submit_baseline = capture_submission_baseline(root, page)
                submit_pages = set(page.context.pages)
                if not submit_baseline.baseline_available:
                    return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": page.url}
                try:
                    submit_btn.scroll_into_view_if_needed(timeout=2500)
                    if paused_before_submit(page):
                        return {"status": "skipped", "reason": "paused_before_submit", "url": page.url}
                    submit_btn.click(timeout=6000)
                except PlaywrightError:
                    return {"status": "submission_unknown", "reason": "indeed_click_interrupted", "url": page.url}
                submit_clicked = True
                if _wait_for_submission_confirmation(page, submit_baseline, submit_pages):
                    evidence.save_submission_evidence(page, market_url, "indeed", "indeed_submitted")
                    return {"status": "submitted", "reason": "", "application_id": job_id, "url": market_url, "company": company}
                if is_blocked(page):
                    return {"status": "blocked", "reason": "captcha_after_submit", "url": page.url, "company": company}
                err_text = extract_visible_validation_error(root, page)
                if err_text:
                    return {"status": "failed", "reason": f"indeed_validation: {err_text}", "url": page.url, "company": company}
                return {"status": "submission_unknown", "reason": "indeed_no_confirmation", "url": page.url}

            next_btn = None
            for cand in root.locator(
                'button[data-testid="continue-button"], button:has-text("Continue"), '
                'button:has-text("Review your application"), button:has-text("Next")'
            ).all():
                try:
                    if cand.is_visible() and cand.is_enabled():
                        next_btn = cand
                        break
                except Exception:
                    continue
            if next_btn is not None:
                pre_url = page.url or ""
                try:
                    next_btn.click(timeout=5000)
                except Exception:
                    try:
                        next_btn.evaluate("el => el.click()")
                    except Exception:
                        pass
                # SmartApply transitions can run async (reCAPTCHA / location save) before URL changes.
                for _ in range(9):
                    page.wait_for_timeout(600)
                    if (page.url or "") != pre_url:
                        break
                    if root.locator('button[data-testid*="submit-application"], button:has-text("Submit your application")').count() > 0:
                        break
                post_url = page.url or ""
                if post_url == pre_url:
                    same_url_streak = (same_url_streak + 1) if pre_url == last_step_url else 1
                    last_step_url = pre_url
                    if same_url_streak >= 2:
                        err_text = extract_visible_validation_error(root, page)
                        if err_text:
                            return {
                                "status": "skipped",
                                "reason": f"indeed_step_validation: {err_text}",
                                "url": market_url,
                                "company": company,
                            }
                else:
                    same_url_streak = 0
                    last_step_url = post_url
                try:
                    page.wait_for_selector("form input, fieldset, [data-testid], button:has-text('Submit')", timeout=6000)
                except Exception:
                    pass
                page.wait_for_timeout(400)
                continue

            break
        except PlaywrightError as exc:
            if "has been closed" in str(exc).lower():
                if submit_clicked:
                    return {"status": "submission_unknown", "reason": "apply_tab_closed_after_submit", "url": market_url, "company": company}
                return {"status": "failed", "reason": "apply_tab_closed", "url": market_url, "company": company}
            raise

    if submit_clicked and _is_submitted_anywhere(page, baseline=submit_baseline, preexisting_pages=submit_pages):
        evidence.save_submission_evidence(page, market_url, "indeed", "indeed_submitted")
        return {"status": "submitted", "reason": "", "application_id": job_id, "url": market_url, "company": company}
    if submit_clicked:
        return {"status": "submission_unknown", "reason": "modal_incomplete_after_submit", "url": market_url, "company": company}
    # No submit control ever appeared: a closed/filled/already-applied posting looks the
    # same as a selector regression, so name the dead posting instead of the generic skip.
    unavailable = unavailable_posting_reason(page)
    if unavailable:
        return {"status": "skipped", "reason": unavailable, "url": market_url, "company": company}
    return {"status": "skipped", "reason": "modal_incomplete_before_submit", "url": market_url, "company": company}


def search_jobs(
    page: Page,
    keywords: str = "AI Engineer",
    location: str = "Remote",
    max_pages: int = 5,
    easily_apply_only: bool = True,
    fromage: int | None = None,
    base_url: str = "https://www.indeed.com",
) -> list[dict[str, str]]:
    """Scrape normalized AI job metadata from Indeed search pages without applying."""
    collected: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for page_num in range(1, max(1, int(max_pages)) + 1):
        url = build_search_url(
            keywords=keywords,
            location=location,
            page_num=page_num,
            easily_apply_only=easily_apply_only,
            fromage=fromage,
            base_url=base_url,
        )
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1200)
        try:
            page.wait_for_selector("[data-jk]", timeout=6000)
        except Exception:
            pass
        if is_blocked(page):
            logger.warning("Indeed block detected while scraping %s", url)
            break

        cards = page.evaluate(
            """() => {
              return [...document.querySelectorAll('[data-jk]')].map(el => {
                const card = el.closest('li, .job_seen_beacon, td.resultContent') || el.parentElement;
                const jk = el.getAttribute('data-jk') || '';
                const titleEl = card?.querySelector('h2.jobTitle, [data-testid="job-title"], span[title]');
                const compEl = card?.querySelector('[data-testid="company-name"], .companyName');
                const locEl = card?.querySelector('[data-testid="text-location"], .companyLocation');
                return {
                  id: jk,
                  title: (titleEl?.innerText || el.innerText || '').trim(),
                  company: (compEl?.innerText || '').trim(),
                  location: (locEl?.innerText || '').trim(),
                  easilyApply: /easily apply/i.test(card?.innerText || ''),
                  url: jk ? `${location.origin}/viewjob?jk=${jk}` : '',
                };
              });
            }"""
        )
        if not cards:
            break
        added = 0
        for c in cards:
            jid = str(c.get("id") or "").strip()
            if not jid or jid in seen_ids:
                continue
            seen_ids.add(jid)
            collected.append(
                {
                    "id": jid,
                    "title": str(c.get("title") or ""),
                    "company": str(c.get("company") or ""),
                    "location": str(c.get("location") or ""),
                    "easilyApply": str(bool(c.get("easilyApply"))),
                    "url": str(c.get("url") or f"{base_url.rstrip('/')}/viewjob?jk={jid}"),
                }
            )
            added += 1
        if added == 0:
            break
    return collected


def apply_from_search_pages(
    page: Page,
    keywords_list: list[str],
    location: str = "Remote",
    easily_apply_only: bool = True,
    fromage: int | None = None,
    base_url: str = "https://www.indeed.com",
    max_pages: int = 10,
    answer_bank: dict[str, str] | None = None,
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    already_ids: set[str] | None = None,
    limit: int | None = None,
    target_sent: int | None = None,
    title_keywords: list[str] | None = None,
    assisted: bool = False,
    assisted_batch: int = 10,
    stop_check: Callable[[], bool] | None = None,
    on_result: Callable[[dict[str, Any]], None] | None = None,
    wait_fn: Callable[[], float] | None = None,
    csv_path: str | Path = "applications.csv",
    checkpoint_path: str | Path | None = None,
) -> dict[str, Any]:
    """Traverse Indeed split-pane search cards and run dry-run or live SmartApply submissions."""
    bank = answer_bank if answer_bank is not None else {}
    prof = profile or {}
    seen = set(already_ids or set())
    from core.common import page_recovery

    _ckpt = page_recovery.PageCheckpoint(
        checkpoint_path or "logs/indeed_checkpoint.json", platform="indeed"
    )
    seen |= _ckpt.skip_ids()
    counts: dict[str, int] = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    blocked_reason = ""
    processed = 0

    def _result_payload() -> dict[str, Any]:
        return {**counts, "blocked": blocked_reason}

    ordered_keywords = list(keywords_list)
    if len(ordered_keywords) > 1:
        from core.common.query_rotation import QueryRotationCursor, rotate_queries

        cursor_path = Path(checkpoint_path or "logs/indeed_checkpoint.json").parent / "query_cursor.json"
        offset = QueryRotationCursor(cursor_path, platform="indeed").claim_next_offset(len(ordered_keywords))
        ordered_keywords = rotate_queries(ordered_keywords, offset)

    for kw in ordered_keywords:
        for page_num in range(1, max(1, int(max_pages)) + 1):
            if stop_check and stop_check():
                return _result_payload()
            if limit is not None and processed >= limit:
                return _result_payload()
            if target_sent is not None and counts["submitted"] >= target_sent:
                return _result_payload()

            search_url = build_search_url(
                keywords=kw,
                location=location,
                page_num=page_num,
                easily_apply_only=easily_apply_only,
                fromage=fromage,
                base_url=base_url,
            )
            logger.info("Indeed split-pane search [%s p.%d]: %s", kw, page_num, search_url)
            page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1400)
            try:
                page.wait_for_selector("[data-jk]", timeout=6500)
            except Exception:
                pass

            if is_blocked(page):
                blocked_reason = "captcha_or_cloudflare"
                return _result_payload()

            if send and not is_logged_in(page):
                blocked_reason = "login_required"
                return _result_payload()

            card_loc = page.locator("[data-jk]")
            card_count = card_loc.count()
            if card_count == 0:
                # Listing cards occasionally hydrate late (lazy React render); retry once before moving on.
                page.wait_for_timeout(2500)
                try:
                    page.wait_for_selector("[data-jk]", timeout=4000)
                except Exception:
                    pass
                card_loc = page.locator("[data-jk]")
                card_count = card_loc.count()
            if card_count == 0:
                logger.info("No cards on Indeed [%s p.%d]; moving to next query.", kw, page_num)
                break

            for idx in range(card_count):
                if stop_check and stop_check():
                    return _result_payload()
                if limit is not None and processed >= limit:
                    return _result_payload()
                if target_sent is not None and counts["submitted"] >= target_sent:
                    return _result_payload()
                if is_blocked(page):
                    blocked_reason = "captcha_or_cloudflare"
                    return _result_payload()

                card = card_loc.nth(idx)
                try:
                    jk = str(card.get_attribute("data-jk") or "").strip()
                    if not jk or jk in seen:
                        continue
                    container_meta = card.evaluate(
                        """el => {
                          const box = el.closest('li, .job_seen_beacon, td.resultContent') || el.parentElement;
                          const titleEl = box?.querySelector('h2.jobTitle, [data-testid="job-title"], span[title]');
                          const compEl = box?.querySelector('[data-testid="company-name"], .companyName');
                          return {
                            title: (titleEl?.innerText || el.innerText || '').trim(),
                            company: (compEl?.innerText || '').trim(),
                            cardText: (box?.innerText || '').trim(),
                          };
                        }"""
                    )
                    title = str(container_meta.get("title") or "")
                    company = str(container_meta.get("company") or "")
                    card_easily_apply = "easily apply" in str(container_meta.get("cardText") or "").lower()
                    dedupe_key = _job_dedupe_key(title, company)
                    if dedupe_key in seen or not _matches_ai_title(title, title_keywords):
                        seen.add(jk)
                        continue

                    seen.add(jk)
                    seen.add(dedupe_key)
                    view_url = f"{base_url.rstrip('/')}/viewjob?jk={jk}"
                    _gate = company_claim(company, csv_path=csv_path, owner="indeed", title=title, url=view_url, job_id=jk, platform="indeed")
                    if _gate:
                        res: dict[str, Any] = {
                            "job_id": jk,
                            "title": title,
                            "company": company,
                            "url": view_url,
                            "status": "skipped",
                            "reason": _gate,
                        }
                        counts["skipped"] += 1
                        processed += 1
                        if on_result:
                            on_result(res)
                        continue

                    if send:
                        _ckpt.mark(jk, "in_progress", title=title, company=company, url=view_url)
                    _dismiss_portal_overlays(page)
                    click_target = page.locator(f'a[data-jk="{jk}"]').first
                    if click_target.count() == 0:
                        click_target = card
                    click_target.scroll_into_view_if_needed()
                    try:
                        click_target.click(timeout=4000)
                    except PlaywrightError:
                        _dismiss_portal_overlays(page)
                        click_target.click(force=True, timeout=4000)
                    page.wait_for_timeout(1200)

                    pane = (
                        page.locator("#jobsearch-ViewjobPaneWrapper").last
                        if page.locator("#jobsearch-ViewjobPaneWrapper").count() > 0
                        else page
                    )
                    if pane.locator('button:has-text("Applied"), button:text-is("Applied"), span:text-is("Applied")').count() > 0:
                        res = {
                            "job_id": jk,
                            "title": title,
                            "company": company,
                            "url": view_url,
                            "status": "skipped",
                            "reason": "already_applied",
                        }
                        counts["skipped"] += 1
                        processed += 1
                        if on_result:
                            on_result(res)
                        continue

                    ea_btn = pane.locator(
                        '[data-testid="viewjob-indeed-apply"], a:has-text("Apply with Indeed"), '
                        'button:has-text("Apply with Indeed"):not([disabled]), button:has-text("Apply now"):not([disabled])'
                    ).first
                    ea_loading = pane.locator('[data-testid="viewjob-indeed-apply-loading"]').count() > 0
                    if ea_btn.count() == 0 and not (
                        (ea_loading or card_easily_apply)
                        and "www.indeed.com" not in base_url.lower()
                        and pane.locator('[data-testid="viewjob-apply"]').count() == 0
                    ):
                        ext_btn = pane.locator('[data-testid="viewjob-apply"]').first
                        offsite_url = (ext_btn.get_attribute("href") or "") if ext_btn.count() > 0 else ""
                        # Direct Career Apply: follow /applystart redirect before ATS dispatch.
                        direct_res: dict[str, Any] | None = None
                        if offsite_url and send and not assisted:
                            try:
                                from core.direct.engine import apply_direct_job, direct_enabled, load_direct_config

                                _direct_cfg = load_direct_config()
                                if direct_enabled(_direct_cfg):
                                    if wait_fn:
                                        wait_fn()
                                    _off_tab = page.context.new_page()
                                    from core.common.tab_registration import adopt_page as _adopt_tab
                                    _adopt_tab(_off_tab, kind="application", platform="indeed",
                                               origin="indeed_offsite_tab", parent_tab_id=tab_id_for_page(page))
                                    try:
                                        target_ext_url = offsite_url
                                        rate_limited_offsite = False
                                        if any(frag in offsite_url.lower() for frag in ("indeed.com/applystart", "indeed.com/rc/clk")):
                                            try:
                                                _off_tab.goto(offsite_url, wait_until="domcontentloaded", timeout=25000)
                                                _off_tab.wait_for_timeout(2200)
                                                if _is_rate_limited(_off_tab):
                                                    rate_limited_offsite = True
                                                else:
                                                    landed = (_off_tab.url or "").strip()
                                                    if landed and "indeed.com/" not in landed.lower():
                                                        target_ext_url = landed
                                            except Exception:
                                                pass
                                        if rate_limited_offsite:
                                            direct_res = {"status": "blocked", "reason": "rate_limited"}
                                        else:
                                            direct_res = apply_direct_job(
                                            page=_off_tab,
                                            job={
                                                "title": title,
                                                "company": company,
                                                "external_url": target_ext_url,
                                                "listing_url": view_url,
                                                "source": "indeed",
                                                "job_id": jk,
                                            },
                                            answer_bank=bank,
                                            profile=prof,
                                            send=send,
                                            answers_path=answers_path or "logs/unknown_questions.json",
                                            config=_direct_cfg,
                                        )
                                        # An offsite career page with no visible submit control is
                                        # often a closed/already-applied posting; distinguish it
                                        # from a selector regression while the tab is still alive.
                                        if direct_res is not None and str(direct_res.get("reason") or "") == "no_submit_button":
                                            _unavail = unavailable_posting_reason(_off_tab)
                                            if _unavail:
                                                direct_res = {**direct_res, "reason": _unavail}
                                    finally:
                                        _keep_off = False
                                        try:
                                            from core.common import human_intervention as _hi
                                            from core.common.tab_registration import tab_is_protected

                                            _keep_off = bool(tab_is_protected(_off_tab) or _hi.page_is_protected(_off_tab))
                                        except Exception:
                                            _keep_off = False
                                        if not _keep_off:
                                            try:
                                                _off_tab.close()
                                            except Exception:
                                                pass
                            except Exception as _direct_exc:
                                direct_res = {
                                    "status": "failed",
                                    "reason": f"direct_career_error: {str(_direct_exc).splitlines()[0][:140]}",
                                }
                        if direct_res is not None and direct_res.get("reason") == "rate_limited":
                            res = {
                                "job_id": jk,
                                "title": title,
                                "company": company,
                                "url": view_url,
                                "status": "blocked",
                                "reason": "rate_limited",
                            }
                            processed += 1
                            if on_result:
                                on_result(res)
                            blocked_reason = "rate_limited"
                            return _result_payload()
                        if direct_res is not None and not (
                            str(direct_res.get("status") or "") == "skipped"
                            and str(direct_res.get("reason") or "").startswith(("unsupported_ats_", "career_target_"))
                        ):
                            dst = str(direct_res.get("status") or "skipped")
                            if dst not in counts:
                                dst = "skipped" if dst in ("needs_review", "blocked", "submission_unknown", "awaiting_submit") else "failed"
                            res = {
                                "job_id": jk,
                                "title": title,
                                "company": company,
                                "url": view_url,
                                "status": dst,
                                "reason": str(direct_res.get("reason") or ""),
                                "application_id": str(direct_res.get("application_id") or ""),
                                "ats": str(direct_res.get("ats") or ""),
                                "direct": bool(direct_res.get("direct")),
                                "application_method": str(direct_res.get("application_method") or "direct"),
                                "match_status": direct_res.get("match_status"),
                            }
                            counts[dst] = counts.get(dst, 0) + 1
                            processed += 1
                            if on_result:
                                on_result(res)
                            continue
                        res = {
                            "job_id": jk,
                            "title": title,
                            "company": company,
                            "url": view_url,
                            "status": "skipped",
                            "reason": "unavailable_offsite_ats",
                            "offsite_url": offsite_url,
                        }
                        if offsite_url and offsite_url.startswith("http"):
                            try:
                                from core.platforms.ats.overflow import record_overflow_url

                                record_overflow_url("indeed", title, company, offsite_url)
                            except Exception:
                                pass
                        counts["skipped"] += 1
                        processed += 1
                        if on_result:
                            on_result(res)
                        continue

                    smart_href = ""
                    if ea_btn.count() > 0:
                        smart_href = (ea_btn.get_attribute("href") or "").strip()
                    if not smart_href:
                        smart_href = (
                            f"https://www.indeed.com/viewjob?jk={jk}"
                            if (ea_loading or card_easily_apply) and "www.indeed.com" not in base_url.lower()
                            else view_url
                        )
                    if not send:
                        res = {
                            "job_id": jk,
                            "title": title,
                            "company": company,
                            "url": view_url,
                            "status": "dry_run",
                            "reason": "dry_run",
                            "smartapply_url": smart_href,
                        }
                        counts["dry_run"] += 1
                        processed += 1
                        if on_result:
                            on_result(res)
                        continue

                    if wait_fn:
                        wait_fn()

                    apply_tab = new_driver_tab(page.context, platform="indeed", origin="indeed_apply_tab")
                    if apply_tab is None:
                        res = {
                            "job_id": jk,
                            "title": title,
                            "company": company,
                            "url": view_url,
                            "status": "failed",
                            "reason": "tab_admission_refused",
                        }
                        counts["failed"] = counts.get("failed", 0) + 1
                        processed += 1
                        if on_result:
                            on_result(res)
                        continue
                    _pre_apply_pages = set(page.context.pages)
                    keep_tab = False
                    try:
                        apply_res = apply_to_job(
                            page=apply_tab,
                            target=smart_href,
                            answer_bank=bank,
                            profile=prof,
                            send=True,
                            answers_path=answers_path,
                            job_title=title,
                            company=company,
                            assisted=assisted,
                            listing_url=view_url,
                        )
                        # In assisted mode the filled form must stay on screen for
                        # the human to review and submit; closing the tab would
                        # throw the completed application away.
                        keep_tab = assisted and apply_res.get("status") == "awaiting_submit"
                    finally:
                        # Register any popup apply tab opened while submitting this job before closing it.
                        adopt_new_pages(_pre_apply_pages, page.context, kind="popup", platform="indeed",
                                        parent_tab_id=tab_id_for_page(page), origin="indeed_apply_popup")
                        if keep_tab:
                            try:
                                from core.browser.tab_manager import get_tab_manager
                                import os as _os
                                _tid = tab_id_for_page(apply_tab)
                                if _tid:
                                    get_tab_manager(_os.environ.get("MK_TAB_STATE_ROOT") or _os.getcwd()).mark_manual_review(
                                        _tid, reason="assisted_handoff")
                            except Exception:
                                pass
                        else:
                            try:
                                release_driver_page(apply_tab, reason="apply_tab_done")
                            except Exception:
                                pass
                            try:
                                if not apply_tab.is_closed() and not tab_is_protected(apply_tab):
                                    apply_tab.close()
                            except Exception:
                                pass
                            for _stray in list(page.context.pages):
                                if _stray not in _pre_apply_pages and _stray is not page:
                                    try:
                                        if tab_is_protected(_stray):
                                            continue
                                        release_driver_page(_stray, reason="stray_popup")
                                    except Exception:
                                        pass
                                    try:
                                        _stray.close()
                                    except Exception:
                                        pass

                    st = str(apply_res.get("status") or "failed")
                    rsn = str(apply_res.get("reason") or "")
                    if send:
                        _ckpt.mark(jk, st, title=title, company=company, url=view_url, reason=rsn)
                    res = {
                        "job_id": jk,
                        "title": title,
                        "company": company,
                        "url": view_url,
                        "status": st,
                        "reason": rsn,
                        "application_id": str(apply_res.get("application_id") or ""),
                    }
                    counts[st] = counts.get(st, 0) + 1
                    processed += 1
                    if on_result:
                        on_result(res)
                    if st == "blocked" or rsn in ("blocked_captcha", "login_required", "rate_limited"):
                        blocked_reason = rsn or "blocked"
                        return _result_payload()
                    if st == "awaiting_submit" and counts.get("awaiting_submit", 0) >= int(assisted_batch):
                        return _result_payload()
                except Exception as exc:
                    verdict = page_recovery.classify_item_exception(exc)
                    if verdict["action"] != "failed":
                        # A closed page/browser is not an application failure:
                        # stop the run and leave the item + remainder pending.
                        _jk = jk if "jk" in locals() else ""
                        _loss = page_recovery.page_loss_kind(page)
                        if _jk:
                            _ckpt.mark(
                                _jk, "page_closed",
                                title=title if "title" in locals() else "",
                                company=company if "company" in locals() else "",
                                reason=verdict["reason"],
                            )
                        blocked_reason = "browser_closed" if _loss != "tab_closed" else "page_closed"
                        logger.warning(
                            "Indeed %s mid-run — stopping without marking the remaining items failed.",
                            blocked_reason,
                        )
                        return _result_payload()
                    processed += 1
                    counts["failed"] += 1
                    if on_result:
                        on_result(
                            {
                                "job_id": jk if "jk" in locals() else "",
                                "title": title if "title" in locals() else "",
                                "company": company if "company" in locals() else "",
                                "url": view_url if "view_url" in locals() else page.url,
                                "status": "failed",
                                "reason": str(exc)[:180],
                            }
                        )

    return _result_payload()
