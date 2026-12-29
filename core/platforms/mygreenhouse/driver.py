"""MyGreenhouse (https://my.greenhouse.io) job search, profile sync, and #application-form driver."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from playwright.sync_api import Error as PlaywrightError, Locator, Page

from core.common.lifecycle import paused_before_submit
from core.common import evidence
from core.common.cover_letters import generate as generate_cover_letter
from core.common.company_guard import guard_reason as company_guard_reason
from core.common.form_filler import (
    _option_matches,
    dismiss_cookie_banner,
    fill_form_fields,
    find_visible_submit_button,
    is_visible_captcha,
)
from core.common.lifecycle import capture_submission_baseline, extract_visible_validation_error
from core.common.logger import get_logger
from core.common.resumes import select_resume_for_job
from core.platforms.ats.overflow import record_overflow_url

logger = get_logger(__name__)

_CONFIRM_RE = re.compile(
    r"(thank you for applying|application has been received|your application was submitted|"
    r"your application has been submitted|thanks for applying|we have received your application|"
    r"application submitted)",
    re.I,
)
_SUBMIT_SELECTORS = (
    'button[type="submit"]:has-text("Submit application")',
    'button[type="submit"]:has-text("Submit Application")',
    "#submit_app",
    'button[type="submit"]',
)

#: Default state file recording boards that hit the Greenhouse email-verification wall.
_VERIFICATION_SKIP_DEFAULT_PATH = "logs/ats_email_verification.json"
_VERIFICATION_SKIP_ENV = "MK_VERIFICATION_SKIP_PATH"
_VERIFICATION_REASON = "greenhouse_email_verification_required"
#: How long a recorded verification wall suppresses re-filling the same board.
VERIFICATION_SKIP_TTL_SEC = 24 * 3600


def _verification_state_path(path: str | Path | None = None) -> Path:
    """Resolve the verification-wall state file (explicit path > env var > default)."""
    if path:
        return Path(path)
    env = os.environ.get(_VERIFICATION_SKIP_ENV, "").strip()
    if env:
        return Path(env)
    return Path(_VERIFICATION_SKIP_DEFAULT_PATH)


def _verification_key(job_url: str, company: str = "", slug: str = "") -> str:
    """Return the board/company slug key for verification-wall bookkeeping."""
    s = (slug or "").strip().lower()
    if s:
        return s
    match = re.search(r"/jobs/([^/?#]+)/[0-9]+", job_url or "")
    if match:
        return match.group(1).strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", (company or "").strip().lower()).strip("_")
    if cleaned:
        return cleaned
    fallback = re.sub(r"[^A-Za-z0-9_-]+", "_", job_url or "").strip("_")
    return fallback[-60:].lower() or "unknown"


def _empty_verification_state() -> dict[str, Any]:
    return {"version": 1, "companies": {}}


def _load_verification_state(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            return _empty_verification_state()
        companies = data.get("companies")
        if not isinstance(companies, dict):
            return _empty_verification_state()
        return {"version": 1, "companies": companies}
    except Exception:
        return _empty_verification_state()


def record_email_verification_wall(
    key: str,
    *,
    now: float | None = None,
    path: str | Path | None = None,
) -> None:
    """Persist that ``key`` hit the Greenhouse email-verification wall (atomic JSON write)."""
    if not key:
        return
    state_path = _verification_state_path(path)
    state = _load_verification_state(state_path)
    ts = time.time() if now is None else float(now)
    state["companies"][key] = {
        "slug": key,
        "recorded_at": ts,
        "recorded_at_iso": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds"),
        "reason": _VERIFICATION_REASON,
    }
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(state_path.suffix + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, state_path)
    except Exception as exc:
        logger.warning("Could not persist email-verification marker for %s: %s", key, exc)


def email_verification_skip_active(
    key: str,
    *,
    now: float | None = None,
    path: str | Path | None = None,
    ttl_sec: float = VERIFICATION_SKIP_TTL_SEC,
) -> bool:
    """Return True when ``key`` was marked within the TTL window; corrupt/missing state is False."""
    if not key:
        return False
    state_path = _verification_state_path(path)
    try:
        if not state_path.exists():
            return False
    except OSError:
        return False
    entry = _load_verification_state(state_path)["companies"].get(key)
    if not isinstance(entry, dict):
        return False
    try:
        recorded_at = float(entry.get("recorded_at", ""))
    except (TypeError, ValueError):
        return False
    now_ts = time.time() if now is None else float(now)
    return (now_ts - recorded_at) < float(ttl_sec)


def extract_job_id_from_url(url: str) -> str | None:
    """Extract stable <company_slug>:<job_id> or numeric job ID from a MyGreenhouse listing URL."""
    match = re.search(r"/jobs/([^/?#]+)/([0-9]+)", url or "")
    if match:
        return f"{match.group(1)}:{match.group(2)}"
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", url or "").strip("_")
    return cleaned[-36:] if cleaned else None


def _job_dedupe_key(title: str, company: str) -> str:
    norm_t = re.sub(r"\s+", " ", (title or "").strip().lower())
    norm_c = re.sub(r"\s+", " ", (company or "").strip().lower())
    return "mg_dedupe:" + hashlib.sha1(f"{norm_t}|{norm_c}".encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def build_search_url(
    keywords: str = "AI Engineer",
    work_type: str = "remote",
    location: str = "",
    page_num: int = 1,
    base_url: str = "https://my.greenhouse.io",
) -> str:
    """Build a MyGreenhouse search URL with query, optional work_type[] filter, and page pagination."""
    root = base_url.rstrip("/")
    params: list[tuple[str, str]] = [("query", keywords.strip() or "AI Engineer")]
    loc = (location or "").strip()
    if loc:
        params.append(("location", loc))
    wt = (work_type or "").strip().lower()
    if wt in {"remote", "hybrid", "in_person"}:
        params.append(("work_type[]", wt))
    if int(page_num) > 1:
        params.append(("page", str(int(page_num))))
    return f"{root}/jobs/search?{urlencode(params)}"


def is_blocked(page: Page) -> bool:
    """Return True when a visible Cloudflare/Turnstile/hCaptcha/reCAPTCHA challenge appears."""
    return is_visible_captcha(page)


def is_logged_in(page: Page) -> bool:
    """Return True when the persistent browser session holds an active MyGreenhouse login."""
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if any(tok in url for tok in ("/sign_in", "/login", "/auth", "accounts.google.com")):
        return False
    try:
        has_nav = page.locator('a[href="/applications"], a[href="/profile"]').count() > 0
        if has_nav:
            return True
        has_signin = page.locator('a:has-text("Sign in"), button:has-text("Sign in"), a:has-text("Create account")').count() > 0
        return not has_signin
    except Exception:
        return True


def _dismiss_mygreenhouse_cookie(page: Page) -> None:
    dismiss_cookie_banner(page)
    try:
        ok_btn = page.locator('button:has-text("Ok")').first
        if ok_btn.count() and ok_btn.is_visible():
            ok_btn.click(timeout=1500)
            page.wait_for_timeout(200)
    except Exception:
        pass


def extract_job_cards(page: Page, scroll_batches: int = 2) -> list[dict[str, str]]:
    """Collect normalized job listings visible on MyGreenhouse /jobs/search after optional scroll loading."""
    _dismiss_mygreenhouse_cookie(page)
    for _ in range(max(0, scroll_batches)):
        try:
            loading = page.locator("text=Loading...").first
            if loading.count() and loading.is_visible():
                loading.scroll_into_view_if_needed()
                page.wait_for_timeout(1400)
            else:
                break
        except Exception:
            break

    raw_cards: list[dict[str, str]] = []
    try:
        raw_cards = page.evaluate(
            """() => {
                const seen = new Set();
                const out = [];
                for (const a of document.querySelectorAll('a[href^="/jobs/"]')) {
                    const href = (a.getAttribute('href') || '').split('?')[0];
                    if (!href || href.includes('/jobs/search') || seen.has(href)) continue;
                    const parts = href.split('/').filter(Boolean);
                    if (parts.length < 3) continue;
                    seen.add(href);
                    const lines = (a.innerText || '').split(/\\n+/).map(s => s.trim()).filter(Boolean);
                    const filtered = lines.filter(l => l.length > 1 && !/^viewed\\b/i.test(l) && !/^posted\\b/i.test(l));
                    const title = filtered[0] || '';
                    const company = filtered[1] || parts[1];
                    const location = filtered.slice(2).join(' · ');
                    out.push({
                        href,
                        slug: parts[1],
                        job_num: parts[2],
                        title,
                        company,
                        location,
                    });
                }
                return out;
            }"""
        )
    except Exception:
        return []

    results: list[dict[str, str]] = []
    for item in raw_cards or []:
        href = str(item.get("href") or "")
        job_id = extract_job_id_from_url(href)
        if not job_id:
            continue
        results.append(
            {
                "id": job_id,
                "slug": str(item.get("slug") or ""),
                "title": str(item.get("title") or "AI Role"),
                "company": str(item.get("company") or ""),
                "location": str(item.get("location") or ""),
                "url": f"https://my.greenhouse.io{href}",
            }
        )
    return results


def _open_profile_modal(page: Page, heading_substr: str) -> Locator | None:
    """Open one named profile dialog on my.greenhouse.io/profile using exact card aria-label buttons."""
    try:
        while page.locator('[role="dialog"]:visible').count() > 0:
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            if page.locator('[role="dialog"]:visible').count() > 0:
                close_b = page.locator('[role="dialog"] button[aria-label="Close"], [role="dialog"] button:has-text("Cancel")').first
                if close_b.count() and close_b.is_visible():
                    close_b.click(force=True)
                    page.wait_for_timeout(300)
                else:
                    break
        low = heading_substr.strip().lower()
        trigger = page.locator(f'button[aria-label="Edit {low}"]').first
        if trigger.count() == 0:
            trigger = page.locator(
                f'xpath=//h4[contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"), "{low}")]/ancestor::section[1]//button'
            ).first
        if trigger.count() and trigger.is_visible():
            trigger.scroll_into_view_if_needed()
            trigger.click(timeout=4000)
            page.wait_for_timeout(500)
            dlg = page.locator('[role="dialog"]').last
            if dlg.count() and dlg.is_visible():
                return dlg
    except Exception as exc:
        logger.warning("Could not open MyGreenhouse profile modal '%s': %s", heading_substr, exc)
    return None


def _save_and_close_modal(page: Page, dlg: Locator) -> bool:
    """Click Save inside a Radix profile dialog and ensure overlay closes cleanly."""
    saved = False
    try:
        save_btn = dlg.locator('button:has-text("Save")').first
        if save_btn.count() and save_btn.is_visible():
            save_btn.click(timeout=5000)
            for _ in range(12):
                page.wait_for_timeout(300)
                if page.locator('[role="dialog"]:visible').count() == 0:
                    saved = True
                    break
    except Exception as exc:
        logger.warning("Failed saving MyGreenhouse modal: %s", exc)
    if page.locator('[role="dialog"]:visible').count() > 0:
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
        except Exception:
            pass
    return saved


_DIAL_PREFIX_COUNTRY: tuple[tuple[str, str], ...] = (
    ("+971", "United Arab Emirates"),
    ("+91", "India"),
    ("+44", "United Kingdom"),
    ("+49", "Germany"),
    ("+65", "Singapore"),
    ("+61", "Australia"),
    ("+33", "France"),
    ("+64", "New Zealand"),
    ("+1", "United States"),
)


def _select_country_combobox(dlg_or_form: Locator, page: Page, phone_value: str) -> bool:
    """Select phone country code matching phone_value prefix if unselected."""
    country_btn = dlg_or_form.locator('button[aria-label="Selected country"]').first
    if not (country_btn.count() and country_btn.is_visible()):
        return False
    cur = (country_btn.inner_text() or "").strip().lower()
    raw_phone = phone_value.strip()
    target_country = next((name for pfx, name in _DIAL_PREFIX_COUNTRY if raw_phone.startswith(pfx)), "United States")
    if "no country" not in cur and target_country.lower() in cur:
        return False
    try:
        country_btn.click(timeout=3000)
        page.wait_for_timeout(300)
        search_box = page.locator('input[aria-label="Search"]:visible, input[placeholder="Search"]:visible').last
        if search_box.count():
            search_box.fill(target_country)
            page.wait_for_timeout(300)
        opt = page.locator(f'li:has-text("{target_country}")').first
        if opt.count() and opt.is_visible():
            opt.click(timeout=3000)
            page.wait_for_timeout(200)
            return True
    except Exception:
        pass
    return False


def _fill_react_select(scope: Locator, page: Page, index_or_input: Locator, query: str) -> bool:
    """Click/type into a React-Select combobox input and select the best matching visible option."""
    try:
        if not (index_or_input.count() and index_or_input.is_visible()):
            return False
        index_or_input.scroll_into_view_if_needed()
        index_or_input.click(force=True, timeout=3000)
        page.wait_for_timeout(350)
        opts = page.locator('[role="option"]:visible')
        q_low = query.lower()
        # First try matching already-rendered options (static menus like Minimum salary, Veteran status, Work type)
        if opts.count() > 0:
            for idx in range(min(opts.count(), 15)):
                txt = (opts.nth(idx).inner_text() or "").strip()
                if txt.lower() == q_low or _option_matches(txt.lower(), q_low) or q_low in txt.lower():
                    opts.nth(idx).click(timeout=2500)
                    page.wait_for_timeout(200)
                    return True
        # Type to refine searchable dropdowns (Location, School, Languages, Hispanic/Disability)
        index_or_input.fill(query)
        page.wait_for_timeout(600)
        opts2 = page.locator('[role="option"]:visible')
        if opts2.count() > 0:
            for idx in range(min(opts2.count(), 15)):
                txt = (opts2.nth(idx).inner_text() or "").strip()
                if txt.lower() == q_low or _option_matches(txt.lower(), q_low) or q_low in txt.lower():
                    opts2.nth(idx).click(timeout=2500)
                    page.wait_for_timeout(200)
                    return True
            opts2.first.click(timeout=2500)
            page.wait_for_timeout(200)
            return True
        page.keyboard.press("Escape")
        return False
    except Exception:
        return False


def setup_profile(page: Page, profile: dict[str, Any], resume_path: str = "./resume.pdf") -> dict[str, Any]:
    """Populate all 9 MyGreenhouse /profile sections cleanly from profile.json and resume.pdf."""
    page.goto("https://my.greenhouse.io/profile", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    if is_blocked(page):
        return {"ok": False, "reason": "captcha_challenge"}
    if not is_logged_in(page):
        return {"ok": False, "reason": "needs_login"}

    _dismiss_mygreenhouse_cookie(page)
    updated: list[str] = []
    initial_text = (page.locator("body").inner_text() or "")

    # 1. Resume upload (only when not yet uploaded so parser doesn't overwrite subsequent custom sections)
    resolved_resume = select_resume_for_job("AI Engineer", profile) or resume_path
    resume_name = Path(resolved_resume).name if resolved_resume else ""
    if resolved_resume and Path(resolved_resume).exists() and (not resume_name or resume_name not in initial_text):
        dlg = _open_profile_modal(page, "Resume")
        if dlg:
            try:
                fi = dlg.locator('input[type="file"]').first
                if fi.count():
                    fi.set_input_files(str(Path(resolved_resume).resolve()))
                    page.wait_for_timeout(2500)
                if _save_and_close_modal(page, dlg):
                    updated.append("resume")
            except Exception as exc:
                logger.warning("Resume upload failed: %s", exc)
                page.keyboard.press("Escape")
    elif resume_name and resume_name in initial_text:
        updated.append("resume_already_present")

    # 2. Contact Info
    dlg = _open_profile_modal(page, "Contact info")
    if dlg:
        try:
            first_name = str(profile.get("firstName") or "")
            last_name = str(profile.get("lastName") or "")
            phone_val = str(profile.get("phoneIndia") or profile.get("phone") or "")
            fn = dlg.locator("#contact-first-name").first
            ln = dlg.locator("#contact-last-name").first
            ph = dlg.locator("#contact-phone").first
            if fn.count():
                fn.fill(first_name)
            if ln.count():
                ln.fill(last_name)
            _select_country_combobox(dlg, page, phone_val)
            if ph.count():
                local_digits = re.sub(r"^\+\d+\s*", "", phone_val).strip()
                ph.fill(local_digits or phone_val)
            loc_combo = dlg.locator('input[id^="react-select-"]').last
            loc_value = ", ".join(
                p for p in (
                    str(profile.get("city") or "").strip(),
                    str(profile.get("state") or "").strip(),
                    str(profile.get("country") or "").strip(),
                )
                if p
            )
            if loc_combo.count() and loc_combo.is_visible() and loc_value:
                _fill_react_select(dlg, page, loc_combo, loc_value)
            if _save_and_close_modal(page, dlg):
                updated.append("contact_info")
        except Exception as exc:
            logger.warning("Contact info update failed: %s", exc)
            page.keyboard.press("Escape")

    # 3. About You bio (<= 500 chars)
    bio_text = str(profile.get("bio") or profile.get("summary") or "").strip()
    if bio_text:
        dlg = _open_profile_modal(page, "About you")
        if dlg:
            try:
                bio_box = dlg.locator("#about-you-bio").first
                if bio_box.count():
                    bio_box.fill(bio_text[:500])
                if _save_and_close_modal(page, dlg):
                    updated.append("about_you")
            except Exception as exc:
                logger.warning("About you update failed: %s", exc)
            page.keyboard.press("Escape")

    # 4. Employment (prepend current Independent AI Engineer role if not already listed)
    if "Independent AI" not in initial_text:
        dlg = _open_profile_modal(page, "Employment")
        if dlg:
            try:
                add_role = dlg.locator('button:has-text("Add another role")').first
                if add_role.count() and add_role.is_visible():
                    add_role.click()
                    page.wait_for_timeout(400)
                comp_in = dlg.locator('input[aria-label="Company"]').last
                title_in = dlg.locator('input[aria-label="Title"]').last
                s_yr = dlg.locator('input[aria-label="Start date year"]').last
                cur_cb = dlg.locator('input[type="checkbox"][name*="isCurrentRole"]').last
                sum_box = dlg.locator('textarea[aria-label="Summary"]').last
                if comp_in.count():
                    comp_in.fill(str(profile.get("currentCompany") or "Independent AI & Digital Solutions"))
                if title_in.count():
                    title_in.fill(str(profile.get("currentTitle") or "Independent AI Engineer & Product Builder"))
                start_month = dlg.locator('input[id^="react-select-"]').nth(-2) if dlg.locator('input[id^="react-select-"]').count() >= 2 else dlg.locator('input[id^="react-select-"]').first
                if start_month.count():
                    _fill_react_select(dlg, page, start_month, "July")
                if s_yr.count():
                    s_yr.fill("2025")
                if cur_cb.count() and not cur_cb.is_checked():
                    cur_cb.check(force=True)
                if sum_box.count():
                    sum_box.fill(
                        "Architecting production Generative AI applications, autonomous agent workflows (LangGraph, MCP), "
                        "RAG pipelines, FastAPI services, and Next.js/TypeScript full-stack SaaS platforms."
                    )
                if _save_and_close_modal(page, dlg):
                    updated.append("employment")
            except Exception as exc:
                logger.warning("Employment update failed: %s", exc)
                page.keyboard.press("Escape")
    else:
        updated.append("employment_already_present")

    # 5. Online Profiles (LinkedIn, GitHub, Portfolio, Website)
    dlg = _open_profile_modal(page, "Online profiles")
    if dlg:
        try:
            for sel, key in (("#linkedin", "linkedin"), ("#github", "github"), ("#portfolio", "portfolio"), ("#website", "website")):
                box = dlg.locator(sel).first
                val = str(profile.get(key) or "")
                if box.count() and val:
                    box.fill(val)
            if _save_and_close_modal(page, dlg):
                updated.append("online_profiles")
        except Exception as exc:
            logger.warning("Online profiles update failed: %s", exc)
            page.keyboard.press("Escape")

    # 6. Skills
    dlg = _open_profile_modal(page, "Skills")
    if dlg:
        try:
            skill_input = dlg.locator("#skills-input").first
            add_btn = dlg.locator('button:has-text("Add")').first
            for skill in ("Python", "Generative AI", "LLMs", "LangGraph", "RAG", "FastAPI", "TypeScript", "React", "Next.js", "Docker", "PyTorch", "MCP"):
                if skill_input.count() and add_btn.count():
                    skill_input.fill(skill)
                    page.wait_for_timeout(150)
                    if add_btn.is_enabled():
                        add_btn.click()
                        page.wait_for_timeout(150)
            if _save_and_close_modal(page, dlg):
                updated.append("skills")
        except Exception as exc:
            logger.warning("Skills update failed: %s", exc)
            page.keyboard.press("Escape")

    # 7. Work Preferences
    dlg = _open_profile_modal(page, "Work preferences")
    if dlg:
        try:
            reloc = dlg.locator("#relocation_1").first
            if reloc.count() and not reloc.is_checked():
                reloc.check(force=True)
            combos = dlg.locator('input[id^="react-select-"]')
            # Known modal order: [0]=Location, [1]=Minimum salary, [2]=Work type, [3]=Employment types, [4]=Languages spoken
            for c_idx, choice in ((1, "$100,000+"), (2, "Remote"), (3, "Full time"), (4, "English")):
                if c_idx < combos.count():
                    _fill_react_select(dlg, page, combos.nth(c_idx), choice)
            title_box = dlg.locator("#desired_job_title").first
            add_btn = dlg.locator('button:has-text("Add")').first
            for jt in ("AI Engineer", "Applied AI Engineer", "Machine Learning Engineer"):
                if title_box.count() and add_btn.count():
                    title_box.fill(jt)
                    page.wait_for_timeout(150)
                    if add_btn.is_enabled():
                        add_btn.click()
                        page.wait_for_timeout(150)
            if _save_and_close_modal(page, dlg):
                updated.append("work_preferences")
        except Exception as exc:
            logger.warning("Work preferences update failed: %s", exc)
            page.keyboard.press("Escape")

    # 8. Voluntary Self-Identification (label-driven so dynamically revealed Race dropdown works reliably)
    dlg = _open_profile_modal(page, "Voluntary self-identification")
    if dlg:
        try:
            for _pass in range(2):
                combos = dlg.locator('input[id^="react-select-"]')
                for c_idx in range(combos.count()):
                    cb = combos.nth(c_idx)
                    lbl = str(
                        cb.evaluate(
                            "el => (el.closest('.select__container')?.querySelector('label')?.innerText || '').trim().toLowerCase()"
                        )
                        or ""
                    )
                    val_cur = str(
                        cb.evaluate(
                            "el => (el.closest('.select__control')?.querySelector('.select__single-value')?.innerText || '').trim()"
                        )
                        or ""
                    )
                    if val_cur:
                        continue
                    choice_opt: str | None = None
                    if "gender" in lbl:
                        choice_opt = "Male"
                    elif "hispanic" in lbl:
                        choice_opt = "No"
                    elif "race" in lbl:
                        choice_opt = "Asian"
                    elif "veteran" in lbl:
                        choice_opt = "I am not a protected veteran"
                    elif "disability" in lbl:
                        choice_opt = "No, I do not have a disability"
                    if choice_opt:
                        _fill_react_select(dlg, page, cb, choice_opt)
                        page.wait_for_timeout(300)
            if _save_and_close_modal(page, dlg):
                updated.append("voluntary_self_identification")
        except Exception as exc:
            logger.warning("Voluntary self-ID update failed: %s", exc)
            page.keyboard.press("Escape")

    return {"ok": True, "updated": updated, "url": page.url}


def _fill_mygreenhouse_identity(form_root: Locator, page: Page, profile: dict[str, Any]) -> None:
    """Ensure #first_name, #last_name, #email, and #phone match profile.json inside form#application-form."""
    first_name = str(profile.get("firstName") or "")
    last_name = str(profile.get("lastName") or "")
    email = str(profile.get("email") or "")
    phone = str(profile.get("phone") or "")

    for selector, target_val, placeholder_tokens in (
        ("#first_name", first_name, ("deepseek",)),
        ("#last_name", last_name, ("teach",)),
        ("#email", email, ("teachdeepseek",)),
    ):
        el = form_root.locator(selector).first
        try:
            if el.count() and el.is_visible():
                cur = (el.input_value() or "").strip()
                if not cur or any(tok in cur.lower() for tok in placeholder_tokens):
                    el.fill(target_val)
        except Exception:
            pass

    _select_country_combobox(form_root, page, phone)
    ph = form_root.locator("#phone").first
    try:
        if ph.count() and ph.is_visible() and not (ph.input_value() or "").strip():
            local_digits = re.sub(r"^\+\d+\s*", "", phone).strip()
            ph.fill(local_digits or phone)
    except Exception:
        pass


def apply_to_job(
    page: Page,
    job: dict[str, Any] | str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    csv_path: str | Path = "applications.csv",
) -> dict[str, Any]:
    """Public entry point: run the application and release tab submission protection."""
    result = _apply_to_job_impl(page, job, answer_bank, profile, send=send,
                                 answers_path=answers_path, csv_path=csv_path)
    _resolve_tab_after_submission(page, result)
    return result


def _resolve_tab_after_submission(page: Page, result: dict[str, Any]) -> None:
    try:
        from core.common.lifecycle import resolve_submission_tab

        resolve_submission_tab(page, status=str((result or {}).get("status") or ""),
                               reason=str((result or {}).get("reason") or ""))
    except Exception:  # noqa: BLE001 - protection bookkeeping must never break a driver
        pass


def _apply_to_job_impl(
    page: Page,
    job: dict[str, Any] | str,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    csv_path: str | Path = "applications.csv",
) -> dict[str, Any]:
    """Open a MyGreenhouse role, activate #application-form, fill all fields, and optionally submit."""
    if isinstance(job, str):
        job_url = job
        title = ""
        company = ""
    else:
        job_url = str(job.get("url") or "")
        title = str(job.get("title") or "")
        company = str(job.get("company") or "")

    _verif_key = _verification_key(
        job_url,
        company,
        slug=str(job.get("slug") or "") if isinstance(job, dict) else "",
    )
    if email_verification_skip_active(_verif_key):
        return {"status": "skipped", "reason": _VERIFICATION_REASON, "url": job_url, "filled": 0}

    _gate = company_guard_reason(company, csv_path, title=title, url=job_url)
    if _gate:
        return {"status": "skipped", "reason": _gate, "url": job_url, "filled": 0}
    from core.common.eligibility import evaluate_posting_eligibility

    if title:
        _pre_elig = evaluate_posting_eligibility(title, "", profile=profile, min_description_chars=0)
        if _pre_elig["decision"] == "ineligible":
            return {"status": "skipped", "reason": _pre_elig["reason"], "url": job_url, "filled": 0}

    last_nav_err: Exception | None = None
    for _attempt in range(2):
        try:
            page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
            last_nav_err = None
            break
        except Exception as exc:
            last_nav_err = exc
            page.wait_for_timeout(1200)
    if last_nav_err is not None:
        return {
            "status": "failed",
            "reason": f"navigation_error: {str(last_nav_err).splitlines()[0][:160]}",
            "url": job_url,
        }
    page.wait_for_timeout(800)

    if is_blocked(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url}
    if not is_logged_in(page):
        return {"status": "blocked", "reason": "needs_login", "url": job_url}

    _dismiss_mygreenhouse_cookie(page)
    try:
        body_full = (page.locator("body").inner_text() or "")[:18000].lower()
    except Exception:
        body_full = ""
    body_head = body_full[:2500]

    if any(tok in body_head for tok in ("you applied", "application submitted", "already applied")):
        return {"status": "skipped", "reason": "already_applied", "url": job_url}
    if any(tok in body_head for tok in ("job is no longer", "position has been filled", "no longer accepting")):
        return {"status": "skipped", "reason": "job_closed", "url": job_url}
    if apply_btn_check := page.locator('button:has-text("Applied"):visible'):
        if apply_btn_check.count() > 0:
            return {"status": "skipped", "reason": "already_applied", "url": job_url}

    if title and len(body_full) >= 160:
        _full_elig = evaluate_posting_eligibility(title, body_full, profile=profile, min_description_chars=160)
        if _full_elig["decision"] != "eligible":
            return {"status": "skipped", "reason": _full_elig["reason"], "url": job_url, "filled": 0}

    if not title:
        try:
            h1 = page.locator("h1").first
            if h1.count():
                title = (h1.inner_text() or "").strip()
        except Exception:
            pass

    apply_btn = page.locator('button:has-text("Apply")').first
    if page.locator("form#application-form").count() == 0:
        if apply_btn.count() and apply_btn.is_visible():
            try:
                apply_btn.click(timeout=5000)
                page.wait_for_timeout(900)
            except Exception as exc:
                return {"status": "skipped", "reason": f"apply_click_failed: {exc}", "url": job_url}
        else:
            if "applied ·" in body_full or "applied \u00b7" in body_full or "you applied" in body_full:
                return {"status": "skipped", "reason": "already_applied", "url": job_url}
            ext = page.locator('a:has-text("Apply"):visible').first
            href = ext.get_attribute("href") if ext.count() else ""
            if href and href.startswith("http") and "my.greenhouse.io" not in href:
                record_overflow_url("mygreenhouse", title, company, href)
                return {"status": "skipped", "reason": "unavailable_offsite_ats", "url": job_url}
            return {"status": "skipped", "reason": "no_apply_button", "url": job_url}

    if "my.greenhouse.io" not in (page.url or "").lower() and "greenhouse.io" not in (page.url or "").lower():
        record_overflow_url("mygreenhouse", title, company, page.url)
        return {"status": "skipped", "reason": "unavailable_offsite_ats", "url": job_url}

    try:
        page.wait_for_selector("form#application-form", timeout=6000)
    except Exception:
        return {"status": "skipped", "reason": "application_form_not_found", "url": job_url}

    form_root = page.locator("form#application-form").first
    _fill_mygreenhouse_identity(form_root, page, profile)

    # Upload resume strictly on #resume (avoid blind resume upload into #cover_letter)
    resume_path = select_resume_for_job(title, profile)
    if resume_path and Path(resume_path).exists():
        res_input = form_root.locator("input#resume").first
        if res_input.count():
            try:
                res_input.set_input_files(str(Path(resume_path).resolve()))
                page.wait_for_timeout(500)
            except (PlaywrightError, OSError) as exc:
                logger.warning("MyGreenhouse resume upload failed (%s)", type(exc).__name__)
                return {"status": "failed", "reason": "resume_upload_failed", "url": job_url}

    # Optionally attach generated cover letter text via Enter manually if button is visible
    manual_cl = form_root.locator('button[aria-label="Enter cover letter manually."]').first
    if manual_cl.count() and manual_cl.is_visible():
        try:
            manual_cl.click(timeout=2000)
            page.wait_for_timeout(200)
            cl_box = form_root.locator('textarea[id*="cover" i], textarea[name*="cover" i]').first
            if cl_box.count() and cl_box.is_visible() and not (cl_box.input_value() or "").strip():
                cl_box.fill(generate_cover_letter(company=company or "your team", role=title or "AI Engineer", profile=profile))
        except Exception:
            pass

    # Fill all remaining form fields scoped strictly to form#application-form
    # Skip file upload loop duplication on #cover_letter by letting fill_form_fields handle non-file + other controls;
    # set resumePath in profile copy ONLY if #resume is empty or no resume uploaded yet
    form_profile = dict(profile or {})
    if form_root.locator("input#resume").count() > 0:
        form_profile["resumePath"] = ""
    try:
        ok, filled, skip_reason = fill_form_fields(
            form_root,
            page,
            answer_bank,
            form_profile,
            answers_path=answers_path,
            job_title=title,
            company=company,
            require_all_required=True,
        )
    except Exception as exc:
        # A single detached field inside a React form must not abort a 100-job run.
        # Observed: Locator.get_attribute timed out on a field that re-rendered
        # mid-inspection and took the whole batch down with it.
        return {
            "status": "failed",
            "reason": f"form_fill_error: {str(exc).splitlines()[0][:140]}",
            "url": job_url,
            "filled": 0,
        }
    if not ok:
        return {"status": "skipped", "reason": skip_reason or "unanswered_required_question", "url": job_url, "filled": filled}

    if is_blocked(page):
        return {"status": "blocked", "reason": "captcha_challenge", "url": job_url, "filled": filled}

    submit_btn = find_visible_submit_button(form_root, _SUBMIT_SELECTORS)
    if submit_btn is None:
        return {"status": "skipped", "reason": "no_submit_button", "url": job_url, "filled": filled}

    if not send:
        return {"status": "dry_run", "reason": "send_disabled", "url": job_url, "filled": filled}

    baseline = capture_submission_baseline(page, page, confirm_re=_CONFIRM_RE)
    if not baseline.baseline_available:
        return {"status": "failed", "reason": "confirmation_baseline_unavailable", "url": job_url, "filled": filled}

    submit_btn.scroll_into_view_if_needed()
    try:
        if paused_before_submit(page):
            return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
        submit_btn.click(timeout=5000)
    except PlaywrightError as exc:
        logger.warning("MyGreenhouse submit click outcome unknown (%s)", type(exc).__name__)
        return {"status": "submission_unknown", "reason": "mygreenhouse_no_confirmation", "url": job_url, "filled": filled}

    body_text = ""
    for _ in range(6):
        page.wait_for_timeout(1000)
        if is_blocked(page):
            return {"status": "blocked", "reason": "captcha_after_submit", "url": job_url, "filled": filled}
        try:
            body_text = (page.locator("body").inner_text() or "")[:18000]
        except PlaywrightError:
            body_text = ""
        cur_path = (page.url or "").split("?", 1)[0].rstrip("/").lower()
        body_low = body_text.lower()
        if "verification code" in body_low or "security code" in body_low:
            record_email_verification_wall(_verif_key)
            return {"status": "skipped", "reason": _VERIFICATION_REASON, "url": job_url, "filled": filled}
        form_gone = page.locator("form#application-form").count() == 0
        path_confirmed = bool(
            cur_path
            and cur_path != baseline.old_path
            and (cur_path.endswith("/confirmation") or "/applications/" in cur_path)
        )
        new_receipt = {m.casefold() for m in _CONFIRM_RE.findall(body_text)} - baseline.previous_matches
        if path_confirmed or new_receipt or (form_gone and ("applied · just now" in body_low or "you applied" in body_low)):
            evidence.save_submission_evidence(page, job_url, "mygreenhouse", "mygreenhouse_submitted")
            return {"status": "submitted", "reason": "mygreenhouse_submitted", "url": job_url, "filled": filled}

    err_text = extract_visible_validation_error(form_root, page)
    if err_text:
        return {"status": "failed", "reason": f"mygreenhouse_validation: {err_text}", "url": job_url, "filled": filled}
    return {"status": "submission_unknown", "reason": "mygreenhouse_no_confirmation", "url": job_url, "filled": filled}
