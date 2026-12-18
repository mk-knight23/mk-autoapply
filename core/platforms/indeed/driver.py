"""Indeed split-pane search & SmartApply (Easily Apply) Playwright driver."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from playwright.sync_api import Error as PlaywrightError, FrameLocator, Locator, Page

from core.common import evidence
from core.common.answers import record_unknown
from core.common.company_guard import claim_for_application as company_claim, guard_reason as company_guard_reason
from core.common.cover_letters import generate as generate_cover_letter
from core.common.form_filler import _option_matches, resolve_field_answer
from core.common.lifecycle import SubmissionBaseline, capture_submission_baseline, extract_visible_validation_error
from core.common.logger import get_logger
from core.common.overlays import dismiss_cookie_consent
from core.common.resumes import select_resume_for_job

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
    """Return the SmartApply iframe FrameLocator if embedded, otherwise the page itself."""
    try:
        frame_sel = 'iframe[src*="smartapply"], iframe[id*="indeed-apply-widget"]'
        if page.locator(frame_sel).count() > 0:
            return page.frame_locator(frame_sel).first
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


def _value_for_named_field(name: str, profile: dict[str, Any]) -> str:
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
        # One dialable number only — never a comma-joined list of every profile phone.
        raw = str(profile.get("phone") or "")
        return re.sub(r"[^\d+]", "", raw.split(",")[0]) if raw else ""
    if "email" in n:
        return str(profile.get("email") or "")
    if n in ("city", "location") or "city" in n:
        return str(profile.get("city") or "")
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


def _ensure_phone_country(page: Page, root: Page | FrameLocator, profile: dict[str, Any]) -> bool:
    """Point the dial-code selector at the number's own country.

    The selector defaults to the job's country (e.g. +44 for a UK posting) while the
    candidate's number is +91/+1/+971. Validation then rejects the phone and Continue
    does nothing, which looks exactly like a CAPTCHA gate. Match the *number's* country,
    never the posting's.
    """
    target_country = _phone_country_for(str(profile.get("phone") or ""))
    if not target_country:
        return False
    try:
        combos = root.locator('[role="combobox"], button[aria-haspopup="listbox"]')
        for i in range(min(combos.count(), 12)):
            combo = combos.nth(i)
            if not combo.is_visible():
                continue
            current = (combo.inner_text() or "").strip()
            if not re.match(r"^\+\d", current):
                continue
            if _phone_country_for(current) == target_country:
                return True
            combo.scroll_into_view_if_needed(timeout=1500)
            combo.click(timeout=3000)
            page.wait_for_timeout(500)
            # Searchable listbox: type to filter when nothing renders.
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
                    return True
            page.keyboard.press("Escape")
    except Exception:
        return False
    return False


def _fill_smartapply_step(
    root: Page | FrameLocator,
    page: Page,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None,
    job_title: str = "",
    company: str = "",
    never_skip: bool = False,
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
    _ensure_phone_country(page, root, profile)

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
        named_val = _value_for_named_field(name_attr, profile)
        if named_val:
            # Replace even when a value is already present: Indeed pre-fills contact
            # fields, and a previous run can leave a contaminated value (three phone
            # numbers comma-joined) that validation rejects forever. Skipping non-empty
            # fields is what kept the step frozen at 13%.
            target_val = _sanitize_phone(named_val) if "phone" in name_attr.lower() else str(named_val).strip()
            _replace_value(field, target_val)
            continue
        if current_value:
            continue
        label_text = _extract_field_label(root, field)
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
                # Never-skip ladder, last rung: a required free-text field with no answer
                # gets a declined-answer marker, never an invented fact. Only for text
                # inputs/textareas — a yes/no, clearance, salary or self-identification
                # question is a claim about the user and must stay unanswered.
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
            # The phone is a +1 number, so the phone's country is United States;
            # this is the dialling code, not a claim about residence.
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
        ans = resolve_field_answer(label_text, answer_bank, profile, company=company, job_title=job_title) or _match_profile(label_text, profile)
        if ans:
            try:
                opt_texts = [
                    (sel.locator("option").nth(j).inner_text() or "").strip()
                    for j in range(sel.locator("option").count())
                ]
            except Exception:
                opt_texts = []
            chosen_label = pick_option_text(opt_texts, str(ans))
            try:
                sel.select_option(label=chosen_label or ans)
            except Exception:
                # Partial option text fallback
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
        # Resume preview pagination is not a question. The page chooser renders as a
        # radio group named `<id>-page` whose options read "Page 1"/"Page 2", labelled by
        # an sr-only "Select a page". Treating it as a required answer skipped every New
        # Zealand application with "unanswered_required_question: Select a page".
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
        ans = resolve_field_answer(q_text, answer_bank, profile, company=company, job_title=job_title) or _match_profile(q_text, profile)
        policy = _authorization_policy(q_text, page, profile)
        if policy == "No":
            # Truthful and ineligible: skip rather than submit a self-disqualifying claim.
            return False, "ineligible_work_authorization"
        if not ans and policy:
            ans = policy
        if ans:
            # Read each radio's own option text (label[for], aria-label, or parent text),
            # then pick the semantically correct option instead of a blind has-text query —
            # a bare label:has-text("Yes") misses options worded "Yes, I am authorized…".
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


def _job_country(page_url: str) -> str:
    """Country of the market being applied to, from the Indeed host."""
    host = (page_url or "").lower()
    for frag, cc in (
        ("in.indeed", "IN"), ("uk.indeed", "GB"), ("ca.indeed", "CA"), ("au.indeed", "AU"),
        ("de.indeed", "DE"), ("sg.indeed", "SG"), ("ae.indeed", "AE"), ("ie.indeed", "IE"),
        ("nz.indeed", "NZ"), ("fr.indeed", "FR"), ("www.indeed", "US"),
    ):
        if frag in host:
            return cc
    return ""


def _authorization_policy(q_text: str, page: Page, profile: dict[str, Any]) -> str | None:
    """Answer 'authorized to work here?' from the profile's own country of record.

    Only ever returns a truthful verdict: yes when the job's market is the country the
    profile states, no otherwise. A 'no' means the application is ineligible, so the
    caller skips the job instead of submitting a self-disqualifying claim or inventing a
    'yes' that would surface at offer stage.
    """
    q = (q_text or "").lower()
    if "sponsor" in q or not any(m in q for m in _AUTH_MARKERS):
        return None
    job_cc = _job_country(page.url)
    home = str(profile.get("country") or "").strip().lower()
    home_cc = _COUNTRY_CODES.get(home, home.upper()[:2] if home else "")
    if not job_cc or not home_cc:
        return None
    return "Yes" if job_cc == home_cc else "No"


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
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        try:
            page.wait_for_timeout(400)
        except Exception:
            return False


def _await_apply_tab(page: Page, timeout_s: float = 12.0) -> Page:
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


def _is_submitted_anywhere(page: Page, baseline: SubmissionBaseline | None = None) -> bool:
    """Check every tab for a confirmation, then the current page.

    The wizard can spawn a second tab, so scoping the check to one page object reports
    real submissions as unknown.
    """
    try:
        for candidate in page.context.pages:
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
            r"(your application has been submitted|application submitted|you've applied to|you have applied to)",
            re.I,
        )
        matches = {m.casefold() for m in confirm_rx.findall(txt)}
        if baseline is not None:
            return bool(matches - baseline.previous_matches)
        return bool(matches)
    except Exception:
        return False


def apply_to_job(
    page: Page,
    target: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    max_steps: int = 10,
    job_title: str = "",
    company: str = "",
    assisted: bool = False,
    never_skip: bool = False,
    csv_path: str | Path = "applications.csv",
    **_kwargs: Any,
) -> dict[str, Any]:
    """Open an Indeed job or SmartApply URL and run dry-run or live multi-step submission."""
    prof = profile or {}
    job_id = extract_job_id_from_url(target) or ""
    is_smartapply = "smartapply.indeed.com" in (target or "").lower()
    url = target if (target or "").startswith("http") else f"https://www.indeed.com/viewjob?jk={target}"

    _gate = company_guard_reason(company, csv_path, title=job_title, url=url)
    if _gate:
        return {"status": "skipped", "reason": _gate, "application_id": "", "url": url, "company": company}

    if not send:
        return {
            "status": "ready",
            "reason": "",
            "application_id": "",
            "url": url,
            "company": company,
            "payload": {"job_id": job_id, "title": job_title, "company": company, "url": url, "smartapply": is_smartapply},
        }

    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1200)
    # SmartApply is a React SPA that mounts well after DOMContentLoaded — the
    # contact-info module was measured appearing ~15s in. Without this wait every
    # step looks empty and the walk reports "modal_incomplete_after_submit".
    try:
        page.wait_for_selector(
            'input[name="names-first-name"], input[name*="first" i], form input',
            timeout=25000,
        )
    except Exception:
        pass
    page.wait_for_timeout(600)

    if is_blocked(page):
        return {"status": "skipped", "reason": "blocked_captcha", "url": page.url, "company": company}

    if "secure.indeed.com/auth" in (page.url or "").lower():
        return {"status": "skipped", "reason": "login_required", "url": page.url, "company": company}

    # If started on /viewjob, inspect apply trigger before stepping SmartApply
    if not is_smartapply:
        if page.locator('[data-testid="viewjob-indeed-apply"], button:has-text("Apply now"), a:has-text("Apply with Indeed")').count() == 0:
            ext = page.locator('[data-testid="viewjob-apply"]').first
            offsite_url = (ext.get_attribute("href") or "") if ext.count() > 0 else ""
            if offsite_url and "secure.indeed.com/auth" in offsite_url:
                return {"status": "skipped", "reason": "login_required", "url": url, "company": company}
            return {
                "status": "skipped",
                "reason": "unavailable_offsite_ats",
                "url": url,
                "company": company,
                "offsite_url": offsite_url,
            }
        trigger = page.locator('[data-testid="viewjob-indeed-apply"], a:has-text("Apply with Indeed"), button:has-text("Apply now")').first
        href = trigger.get_attribute("href") or ""
        if href:
            page.goto(href, wait_until="domcontentloaded", timeout=30000)
        else:
            trigger.click()
        page.wait_for_timeout(1400)

    # The apply flow often opens its own tab. Driving the original page reloads the
    # module and loses its state — and worse, the confirmation lands in the tab we are
    # not watching, so a real submission gets recorded as a failure.
    page = _await_apply_tab(page)

    if is_blocked(page):
        return {"status": "skipped", "reason": "blocked_captcha", "url": page.url, "company": company}
    if "secure.indeed.com/auth" in (page.url or "").lower():
        return {"status": "skipped", "reason": "login_required", "url": page.url, "company": company}

    submit_clicked = False
    submit_baseline: SubmissionBaseline | None = None
    for _step in range(max_steps):
        # Success first: a confirmation page must never be read as "already applied".
        if submit_clicked and _is_submitted_anywhere(page, baseline=submit_baseline):
            evidence.save_submission_evidence(page, url, "indeed", "indeed_submitted")
            return {"status": "submitted", "reason": "", "application_id": job_id, "url": url, "company": company}
        if _already_applied(page):
            return {
                "status": "skipped",
                "reason": "already_applied",
                "application_id": job_id,
                "url": url,
                "company": company,
            }
        if is_blocked(page):
            return {"status": "blocked", "reason": "blocked_captcha", "url": page.url, "company": company}
        if _is_rate_limited(page):
            return {"status": "blocked", "reason": "rate_limited", "url": page.url, "company": company}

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
        )
        if not ok:
            return {"status": "skipped", "reason": err_reason, "url": url, "company": company}

        if assisted:
            # Hand the step to the human immediately. Clicking Continue here is what
            # made this look like a broken driver: the transition is reCAPTCHA-gated,
            # so the click re-renders the same module until max_steps is exhausted.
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
            dismiss_cookie_consent(page)
            submit_baseline = capture_submission_baseline(root, page)
            clicked = False
            try:
                submit_btn.scroll_into_view_if_needed(timeout=2500)
                submit_btn.click(timeout=6000)
                clicked = True
            except PlaywrightError:
                # A pointer-intercepted button (overlay, sticky footer) still accepts a
                # direct DOM click. Measured on SimplyHired's handed-off review module,
                # where the normal click timed out on every job.
                try:
                    submit_btn.evaluate("el => el.click()")
                    clicked = True
                except PlaywrightError:
                    clicked = False
            if not clicked:
                return {
                    "status": "failed",
                    "reason": "submit_click_intercepted",
                    "url": page.url,
                    "company": company,
                }
            submit_clicked = True
            page.wait_for_timeout(2500)
            if _is_submitted_anywhere(page, baseline=submit_baseline):
                evidence.save_submission_evidence(page, url, "indeed", "indeed_submitted")
                return {"status": "submitted", "reason": "", "application_id": job_id, "url": url, "company": company}
            if is_blocked(page):
                return {"status": "blocked", "reason": "captcha_after_submit", "url": page.url, "company": company}
            err_text = extract_visible_validation_error(root, page)
            if err_text:
                return {"status": "failed", "reason": f"indeed_validation: {err_text}", "url": page.url, "company": company}
            continue

        # One visible Continue among many hidden responsive duplicates: `.first` can be
        # an invisible copy, which made the step look unadvanceable (modal_incomplete).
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
            try:
                next_btn.click(timeout=5000)
            except Exception:
                try:
                    next_btn.evaluate("el => el.click()")
                except Exception:
                    pass
            page.wait_for_timeout(1500)
            # Each module is its own mount; give it time to paint before the next
            # inspection pass, otherwise fields are read as empty.
            try:
                page.wait_for_selector("form input, fieldset, [data-testid]", timeout=12000)
            except Exception:
                pass
            page.wait_for_timeout(900)
            continue

        break

    if submit_clicked and _is_submitted_anywhere(page, baseline=submit_baseline):
        evidence.save_submission_evidence(page, url, "indeed", "indeed_submitted")
        return {"status": "submitted", "reason": "", "application_id": job_id, "url": url, "company": company}
    if submit_clicked:
        return {"status": "submission_unknown", "reason": "modal_incomplete_after_submit", "url": url, "company": company}
    return {"status": "skipped", "reason": "modal_incomplete_after_submit", "url": url, "company": company}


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
        page.wait_for_timeout(1400)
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
) -> dict[str, Any]:
    """Traverse Indeed split-pane search cards and run dry-run or live SmartApply submissions."""
    bank = answer_bank if answer_bank is not None else {}
    prof = profile or {}
    seen = set(already_ids or set())
    counts: dict[str, int] = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    blocked_reason = ""
    processed = 0

    def _result_payload() -> dict[str, Any]:
        return {**counts, "blocked": blocked_reason}

    for kw in keywords_list:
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
            page.wait_for_timeout(1600)

            if is_blocked(page):
                blocked_reason = "captcha_or_cloudflare"
                return _result_payload()

            if send and not is_logged_in(page):
                blocked_reason = "login_required"
                return _result_payload()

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
                          };
                        }"""
                    )
                    title = str(container_meta.get("title") or "")
                    company = str(container_meta.get("company") or "")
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

                    card.scroll_into_view_if_needed()
                    card.click(timeout=5000)
                    page.wait_for_timeout(1200)

                    pane = page.locator("#jobsearch-ViewjobPaneWrapper, main").last
                    if pane.locator('button:has-text("Applied"), span:has-text("Applied")').count() > 0:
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

                    ea_btn = pane.locator('[data-testid="viewjob-indeed-apply"], a:has-text("Apply with Indeed")').first
                    if ea_btn.count() == 0:
                        ext_btn = pane.locator('[data-testid="viewjob-apply"]').first
                        offsite_url = (ext_btn.get_attribute("href") or "") if ext_btn.count() > 0 else ""
                        # Direct Career Apply: click through to the employer's own application
                        # page (the offsite target) and apply there via its ATS driver.
                        direct_res: dict[str, Any] | None = None
                        if offsite_url and send and not assisted:
                            try:
                                from core.direct.engine import apply_direct_job, direct_enabled, load_direct_config

                                _direct_cfg = load_direct_config()
                                if direct_enabled(_direct_cfg):
                                    if wait_fn:
                                        wait_fn()
                                    _off_tab = page.context.new_page()
                                    try:
                                        direct_res = apply_direct_job(
                                            page=_off_tab,
                                            job={
                                                "title": title,
                                                "company": company,
                                                "external_url": offsite_url,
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
                                    finally:
                                        try:
                                            _off_tab.close()
                                        except Exception:
                                            pass
                            except Exception as _direct_exc:
                                direct_res = {
                                    "status": "failed",
                                    "reason": f"direct_career_error: {str(_direct_exc).splitlines()[0][:140]}",
                                }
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
                        counts["skipped"] += 1
                        processed += 1
                        if on_result:
                            on_result(res)
                        continue

                    smart_href = (ea_btn.get_attribute("href") or "").strip() or view_url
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

                    apply_tab = page.context.new_page()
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
                        )
                        # In assisted mode the filled form must stay on screen for
                        # the human to review and submit; closing the tab would
                        # throw the completed application away.
                        keep_tab = assisted and apply_res.get("status") == "awaiting_submit"
                    finally:
                        if not keep_tab:
                            try:
                                apply_tab.close()
                            except Exception:
                                pass

                    if apply_res.get("reason") in ("blocked_captcha", "login_required"):
                        blocked_reason = str(apply_res["reason"])
                        return _result_payload()

                    st = str(apply_res.get("status") or "failed")
                    res = {
                        "job_id": jk,
                        "title": title,
                        "company": company,
                        "url": view_url,
                        "status": st,
                        "reason": str(apply_res.get("reason") or ""),
                        "application_id": str(apply_res.get("application_id") or ""),
                    }
                    counts[st] = counts.get(st, 0) + 1
                    processed += 1
                    if on_result:
                        on_result(res)
                    if st == "awaiting_submit" and counts.get("awaiting_submit", 0) >= int(assisted_batch):
                        return _result_payload()
                except Exception as exc:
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
