"""Platform profile adapters: verify and populate a candidate profile on each board.

Every adapter implements ``verify(page, payload)`` (read-only inspection) and
``populate(page, payload, answers, send)`` (fill missing facts; click Save only when
``send=True``). Adapters only *add* missing information — existing values the operator
already saved on a platform are never overwritten.
"""

from __future__ import annotations

import json
from typing import Any

from core.profile.base import ProfileAdapter, ProfileStatus, is_login_wall


# --------------------------------------------------------------------------- helpers


def _read_values(page: Any, selectors: dict[str, str]) -> dict[str, Any]:
    """Read form values (or element text) for a map of name -> CSS selector."""
    try:
        return page.evaluate(
            """(sels) => {
              const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
              const out = {};
              for (const [key, sel] of Object.entries(sels)) {
                const els = [...document.querySelectorAll(sel)];
                const el = els.find(e => e && e.getClientRects().length > 0) || els[0];
                if (!el) { out[key] = null; continue; }
                out[key] = clean(el.value !== undefined ? el.value : el.innerText);
              }
              return out;
            }""",
            selectors,
        )
    except Exception:
        return {}


def _label_values(page: Any, prefixes: list[str]) -> dict[str, str]:
    """Return the value shown after a label's newline (react-select labels render as
    "Question*\\nChosen value")."""
    try:
        rows = page.evaluate(
            """(prefixes) => {
              const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
              const out = {};
              for (const l of document.querySelectorAll('label')) {
                const t = (l.innerText || '').trim();
                if (!t.includes('\\n')) continue;
                const first = clean(t.split('\\n')[0]).toLowerCase();
                for (const p of prefixes) {
                  if (first.includes(p.toLowerCase())) {
                    out[p] = clean(t.split('\\n').slice(1).join(' '));
                  }
                }
              }
              return out;
            }""",
            prefixes,
        )
        return rows or {}
    except Exception:
        return {}


def _fill_if_empty(page: Any, selector: str, value: str, filled: list[str], field_name: str) -> bool:
    if not value:
        return False
    try:
        from core.common.form_filler import safe_fill_text

        loc = page.locator(selector).first
        if loc.count() == 0 or not loc.is_visible():
            return False
        if (loc.input_value() or "").strip():
            return False
        safe_fill_text(loc, str(value), page)
        filled.append(field_name)
        return True
    except Exception:
        return False


def _click_first(page: Any, selectors: tuple[str, ...]) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=4000)
                return True
        except Exception:
            continue
    return False


# --------------------------------------------------------------------------- Wellfound


class WellfoundProfileAdapter(ProfileAdapter):
    platform = "wellfound"
    url = "https://wellfound.com/profile/edit"

    _FIELDS = {
        "name": "#form-input--name",
        "bio": "#form-input--bio",
        "website": "#form-input--onlineBioUrl",
        "linkedin": "#form-input--linkedinUrl",
        "github": "#form-input--githubUrl",
        "twitter": "#form-input--twitterUrl",
        "what_ive_built": "#form-input--whatIveBuilt",
    }

    def verify(self, page: Any, payload: dict[str, Any]) -> ProfileStatus:
        page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2800)
        if is_login_wall(page):
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["Wellfound session is signed out"])
        vals = _read_values(page, self._FIELDS)
        if vals.get("name") is None:
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["profile edit form not found"])

        labels = _label_values(page, ["where are you based", "select your primary role", "years of experience"])
        missing: list[str] = []
        for key in ("name", "bio", "website", "linkedin", "github", "what_ive_built"):
            if not str(vals.get(key) or "").strip():
                missing.append(key)
        for key, label in (
            ("location", "where are you based"),
            ("primary_role", "select your primary role"),
            ("years_experience", "years of experience"),
        ):
            if not str(labels.get(label) or "").strip():
                missing.append(key)

        status = "ready" if not missing else "incomplete"
        notes = []
        if missing:
            notes.append("missing fields: " + ", ".join(missing))
        return ProfileStatus(self.platform, status, url=page.url, missing=missing, notes=notes)

    def populate(self, page: Any, payload: dict[str, Any], answers: dict[str, str] | None = None, send: bool = False) -> ProfileStatus:
        before = self.verify(page, payload)
        if before.status == "needs_login":
            return before
        filled: list[str] = []
        targets = {
            "name": (self._FIELDS["name"], payload.get("full_name", ""), "name"),
            "bio": (self._FIELDS["bio"], payload.get("bio", ""), "bio"),
            "website": (self._FIELDS["website"], payload.get("website", ""), "website"),
            "linkedin": (self._FIELDS["linkedin"], payload.get("linkedin", ""), "linkedin"),
            "github": (self._FIELDS["github"], payload.get("github", ""), "github"),
            "twitter": (self._FIELDS["twitter"], payload.get("twitter", ""), "twitter"),
            "what_ive_built": (self._FIELDS["what_ive_built"], payload.get("what_ive_built", ""), "what_ive_built"),
        }
        for key, (sel, val, label) in targets.items():
            if key in before.missing or not _read_values(page, {key: sel}).get(key):
                _fill_if_empty(page, sel, str(val or ""), filled, label)

        saved = False
        notes = list(before.notes)
        remaining_selects = [m for m in before.missing if m in ("location", "primary_role", "years_experience")]
        if remaining_selects:
            notes.append("react-select fields need a manual pick: " + ", ".join(remaining_selects))
        if send and filled:
            saved = _click_first(page, ('button:has-text("Save")', 'button:has-text("Update profile")', 'button:has-text("Complete profile")', 'button[type="submit"]'))
            if not saved:
                notes.append("filled in the form but no Save/Update button was found — profile not persisted")
            else:
                page.wait_for_timeout(1200)
        after = self.verify(page, payload) if saved else before
        return ProfileStatus(
            self.platform,
            after.status if saved else ("incomplete" if (before.missing and not filled) else ("ready" if not [m for m in before.missing if m not in filled and m not in remaining_selects] else "incomplete")),
            url=self.url,
            missing=list(after.missing) if saved else [m for m in before.missing if m not in filled],
            filled=filled,
            notes=notes,
            saved=saved,
        )


# --------------------------------------------------------------------------- ZipRecruiter


class ZipRecruiterProfileAdapter(ProfileAdapter):
    platform = "ziprecruiter"
    url = "https://www.ziprecruiter.com/profile"
    edit_url = "https://www.ziprecruiter.com/profile/edit/about-me"

    _ABOUT_IDS = {
        "first_name": "input[aria-label='First name']",
        "last_name": "input[aria-label='Last name']",
        "phone": "input[aria-label='Phone number']",
        "headline": "textarea[aria-label='Headline']",
        "location": "input[aria-label='Residence location']",
        "preferred_location": "input[aria-label='Preferred job city']",
    }

    def _profile_sections(self, page: Any) -> dict[str, bool]:
        try:
            arias = page.evaluate(
                "() => [...document.querySelectorAll('button')].map(b => (b.getAttribute('aria-label') || '').trim()).filter(Boolean)"
            ) or []
        except Exception:
            arias = []
        joined = " | ".join(str(a).lower() for a in arias)
        return {
            "about_me": "edit about me" in joined,
            "executive_summary": "executive summary" in joined,
            "work_experience": ("add work experience" in joined) or (" at " in joined and "edit " in joined),
            "education": ("add education" in joined) or ("btech" in joined) or ("education" in joined),
            "skills": "edit skills" in joined or "add skills" in joined,
        }

    def verify(self, page: Any, payload: dict[str, Any]) -> ProfileStatus:
        page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3200)
        if is_login_wall(page):
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["ZipRecruiter session is signed out"])
        sections = self._profile_sections(page)
        if not sections.get("about_me"):
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["profile sections not visible — signed out or captcha"])

        page.goto(self.edit_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2800)
        vals = _read_values(page, self._ABOUT_IDS)
        radios: dict[str, bool] = {}
        try:
            radios = page.evaluate(
                """() => {
                  const out = {};
                  for (const name of ['jobPreferences.remoteOk', 'jobPreferences.relocateOk']) {
                    const els = [...document.querySelectorAll(`input[name="${name}"]`)];
                    out[name] = els.some(e => e.checked);
                  }
                  return out;
                }"""
            ) or {}
        except Exception:
            radios = {}

        missing: list[str] = []
        for key in ("first_name", "last_name", "phone", "headline", "location"):
            if not str(vals.get(key) or "").strip():
                missing.append(key)
        for key in ("about_me", "executive_summary", "work_experience", "education", "skills"):
            if not sections.get(key):
                missing.append(f"section:{key}")
        if not radios.get("jobPreferences.remoteOk"):
            missing.append("remote_ok")
        status = "ready" if not missing else "incomplete"
        notes = []
        if missing:
            notes.append("missing: " + ", ".join(missing))
        return ProfileStatus(self.platform, status, url=page.url, missing=missing, notes=notes)

    def populate(self, page: Any, payload: dict[str, Any], answers: dict[str, str] | None = None, send: bool = False) -> ProfileStatus:
        before = self.verify(page, payload)
        if before.status == "needs_login":
            return before
        filled: list[str] = []
        try:
            page.goto(self.edit_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            _fill_if_empty(page, self._ABOUT_IDS["first_name"], payload.get("first_name", ""), filled, "first_name")
            _fill_if_empty(page, self._ABOUT_IDS["last_name"], payload.get("last_name", ""), filled, "last_name")
            _fill_if_empty(page, self._ABOUT_IDS["phone"], payload.get("phone", ""), filled, "phone")
            _fill_if_empty(page, self._ABOUT_IDS["headline"], payload.get("headline", "") or payload.get("bio", ""), filled, "headline")
            # Job-preference radios: only click when unanswered (never flip an existing choice).
            pref_pairs = []
            if isinstance(payload.get("remote_ok"), bool):
                pref_pairs.append(("jobPreferences.remoteOk", "true" if payload["remote_ok"] else "false"))
            if isinstance(payload.get("relocate_ok"), bool):
                pref_pairs.append(("jobPreferences.relocateOk", "true" if payload["relocate_ok"] else "false"))
            for name, want in pref_pairs:
                try:
                    els = page.locator(f'input[name="{name}"]')
                    if els.count() > 0:
                        checked = page.evaluate(
                            "(n) => [...document.querySelectorAll(`input[name=\"${n}\"]`)].some(e => e.checked)", name
                        )
                        if not checked:
                            target = page.locator(f'input[name="{name}"][value="{want}"]').first
                            if target.count():
                                target.check(force=True)
                                filled.append(name.split(".")[-1])
                except Exception:
                    pass
        except Exception as exc:
            return ProfileStatus(self.platform, "error", url=page.url, notes=[f"populate error: {str(exc)[:120]}"])

        saved = False
        notes: list[str] = []
        if send and filled:
            saved = _click_first(page, ('button:has-text("Save")', 'button:has-text("Save changes")', 'button:has-text("Update")', 'button[type="submit"]'))
            if saved:
                page.wait_for_timeout(1200)
            else:
                notes.append("filled in the form but no Save button was found — profile not persisted")
        if before.missing:
            notes.append("still missing (needs manual/section editor): " + ", ".join(m for m in before.missing if m not in filled))
        return ProfileStatus(
            self.platform,
            "ready" if not [m for m in before.missing if m not in filled] else "incomplete",
            url=self.url,
            missing=[m for m in before.missing if m not in filled],
            filled=filled,
            notes=notes,
            saved=saved,
        )


# --------------------------------------------------------------------------- Indeed


class IndeedProfileAdapter(ProfileAdapter):
    platform = "indeed"
    url = "https://profile.indeed.com/"

    def verify(self, page: Any, payload: dict[str, Any]) -> ProfileStatus:
        page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        # Indeed's profile is a client-rendered page: one fixed wait sometimes read an empty
        # body and reported resume/name missing (false "incomplete"). Poll briefly for
        # meaningful content instead of trusting the first paint.
        text = ""
        low = ""
        for _attempt in range(6):
            page.wait_for_timeout(1500)
            try:
                text = (page.locator("body").first.inner_text(timeout=3000) or "")[:8000]
            except Exception:
                text = ""
            low = text.lower()
            if "resume" in low or "profile" in low or "preferences" in low:
                break
        if is_login_wall(page):
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["Indeed session is signed out"])
        if "sign in" in low and "resume" not in low and "profile" not in low:
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["Indeed sign-in prompt on profile page"])
        missing: list[str] = []
        has_resume = any(k in low for k in ("resume options", "preview resume", "update resume", "resume"))
        if not has_resume:
            missing.append("resume")
        if payload.get("full_name") and payload["full_name"].split()[0].lower() not in low:
            missing.append("name_visible")
        status = "ready" if not missing else "incomplete"
        notes = ["profile page reachable with active session"]
        if missing:
            notes.append("missing: " + ", ".join(missing))
        return ProfileStatus(self.platform, status, url=page.url, missing=missing, notes=notes)

    def populate(self, page: Any, payload: dict[str, Any], answers: dict[str, str] | None = None, send: bool = False) -> ProfileStatus:
        before = self.verify(page, payload)
        if before.status == "needs_login":
            return before
        filled: list[str] = []
        notes = list(before.notes)
        if "resume" in before.missing and send:
            from core.profile.payload import resolve_resume

            try:
                fi = page.locator('input[type="file"]').first
                if fi.count() > 0:
                    fi.set_input_files(resolve_resume(payload, profile=payload.get("raw_profile")))
                    filled.append("resume")
                    page.wait_for_timeout(800)
                else:
                    notes.append("no file input on profile page to upload the resume")
            except Exception as exc:
                notes.append(f"resume upload failed: {str(exc)[:100]}")
        elif "resume" in before.missing:
            notes.append("dry-run: resume upload skipped (pass --send)")
        missing = [m for m in before.missing if m not in filled]
        return ProfileStatus(self.platform, "ready" if not missing else "incomplete", url=self.url, missing=missing, filled=filled, notes=notes, saved=bool(filled))


# --------------------------------------------------------------------------- MyGreenhouse


class MyGreenhouseProfileAdapter(ProfileAdapter):
    platform = "mygreenhouse"
    url = "https://my.greenhouse.io/profile"

    def verify(self, page: Any, payload: dict[str, Any]) -> ProfileStatus:
        from core.platforms.mygreenhouse import is_blocked, is_logged_in

        page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2200)
        if is_blocked(page):
            return ProfileStatus(self.platform, "blocked", url=page.url, notes=["captcha challenge on my.greenhouse.io"])
        if not is_logged_in(page):
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=["my.greenhouse.io session is signed out"])
        try:
            text = (page.locator("body").first.inner_text(timeout=4000) or "")[:2000].lower()
        except Exception:
            text = ""
        missing: list[str] = []
        if not any(k in text for k in ("about you", "profile", "resume")):
            missing.append("profile_sections")
        return ProfileStatus(self.platform, "ready" if not missing else "incomplete", url=page.url, missing=missing, notes=["session verified"])

    def populate(self, page: Any, payload: dict[str, Any], answers: dict[str, str] | None = None, send: bool = False) -> ProfileStatus:
        before = self.verify(page, payload)
        if before.status not in ("ready", "incomplete") or not send:
            if not send:
                before.notes.append("dry-run: pass --send to sync the 9 /profile sections")
            return before
        from core.platforms.mygreenhouse import setup_profile

        try:
            res = setup_profile(page, payload.get("raw_profile") or payload.get("_profile") or {})
            ok = bool(res.get("ok")) if isinstance(res, dict) else bool(res)
            return ProfileStatus(self.platform, "ready" if ok else "incomplete", url=self.url, filled=["sections"], notes=[f"setup_profile ok={ok}"], saved=ok)
        except Exception as exc:
            return ProfileStatus(self.platform, "error", url=page.url, notes=[f"setup_profile error: {str(exc)[:120]}"])


# --------------------------------------------------------------------------- Generic (other boards)


class GenericProfileAdapter(ProfileAdapter):
    """Login/session check for boards whose profile URL is not yet automatable."""

    def __init__(self, platform: str, url: str) -> None:
        self.platform = platform
        self.url = url

    def verify(self, page: Any, payload: dict[str, Any]) -> ProfileStatus:
        if not self.url:
            return ProfileStatus(self.platform, "unsupported", url="", notes=["no known profile page for this platform"])
        page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        if is_login_wall(page):
            return ProfileStatus(self.platform, "needs_login", url=page.url, notes=[f"{self.platform} session is signed out"])
        try:
            text = (page.locator("body").first.inner_text(timeout=3000) or "")[:400].replace("\n", " | ")
        except Exception:
            text = ""
        low = text.lower()
        if "page not found" in low or "404" in low or "doesn't exist" in low:
            return ProfileStatus(self.platform, "unsupported", url=page.url, notes=["profile URL not found; adapter needs a verified profile path"])
        return ProfileStatus(self.platform, "unverified", url=page.url, notes=["session alive; profile completeness not automated for this platform yet"])

    def populate(self, page: Any, payload: dict[str, Any], answers: dict[str, str] | None = None, send: bool = False) -> ProfileStatus:
        return self.verify(page, payload)


# --------------------------------------------------------------------------- registry

_ADAPTERS: dict[str, ProfileAdapter] = {
    "wellfound": WellfoundProfileAdapter(),
    "ziprecruiter": ZipRecruiterProfileAdapter(),
    "indeed": IndeedProfileAdapter(),
    "mygreenhouse": MyGreenhouseProfileAdapter(),
    "dice": GenericProfileAdapter("dice", "https://www.dice.com/dashboard"),
    "builtin": GenericProfileAdapter("builtin", "https://builtin.com/profile"),
    "linkedin": GenericProfileAdapter("linkedin", "https://www.linkedin.com/in/"),
}

# Platforms whose application flow is a handoff into another platform's profile.
ALIASES: dict[str, str] = {
    "glassdoor": "indeed",
    "simplyhired": "indeed",
}

# Platforms with no candidate profile concept.
NOT_APPLICABLE: set[str] = {"ats", "hiringcafe"}

PROFILE_PLATFORMS: tuple[str, ...] = ("wellfound", "ziprecruiter", "indeed", "mygreenhouse", "dice", "builtin", "linkedin")


def get_adapter(platform: str) -> ProfileAdapter | None:
    platform = (platform or "").strip().lower()
    if platform in NOT_APPLICABLE:
        return None
    target = ALIASES.get(platform, platform)
    return _ADAPTERS.get(target)


def list_platforms() -> list[str]:
    return list(PROFILE_PLATFORMS)


def json_dump_status(status: ProfileStatus) -> str:
    return json.dumps(status.to_dict(), ensure_ascii=False)
