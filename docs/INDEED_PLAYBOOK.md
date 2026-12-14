# Indeed Playbook (`core/platforms/indeed/`)

Isolated split-pane search & **SmartApply (`Apply with Indeed`)** automation running inside the single persistent Chrome window (`127.0.0.1:9222`, `user_data/`), reusing 100% of `core/common/` (`answers.py`, `cover_letters.py`, `resumes.py`, `logger.py`, `queue_state.py`, `throttle.py`).

---

## 1. Platform Mechanics & Verified Live DOM Behavior

> **Verified live 2026-12-10** (first time this driver was exercised against a real
> account). Three findings changed the driver; see §5.

1. **Search URLs & Pagination (`build_search_url`)**:
   - Base endpoint: `https://www.indeed.com/jobs` (supports regional subdomains via `indeed.base_url`, e.g. `https://in.indeed.com`, `https://uk.indeed.com`).
   - Query parameters:
     - `q=` — AI job title keywords (`"AI Engineer"`, `"Generative AI Engineer"`, `"LLM Engineer"`, `"AI Platform Engineer"`, etc.)
     - `l=` — Location (`"Remote"`, `"United States"`, `"India"`, etc.)
     - `sc=0kf:attr(DSQF7);` — Optional `easily_apply_only` URL filter parameter
     - `fromage=` — Optional recency filter in days (`1`, `3`, `7`, `14`)
     - `start=` — Pagination offset `(page - 1) * 10` (`start=10`, `20`, `30`, ...)
2. **Split-Pane Job Inspection (`[data-jk]` + `#jobsearch-ViewjobPaneWrapper`)**:
   - Every result card carries a unique 16-char Job Key (`data-jk`), plus URL tracking `vjk=`.
   - Clicking `[data-jk]` loads the right split-pane view (`#jobsearch-ViewjobPaneWrapper`) without page reload thrashing.
   - **Application Button Classification**:
     - **Native SmartApply (`[data-testid="viewjob-indeed-apply"]`)**: `<a href="https://smartapply.indeed.com/beta/indeedapply/applybyapplyablejobid?...">Apply with Indeed</a>`.
     - **Offsite ATS (`[data-testid="viewjob-apply"]`)**: `"Apply on company site"` — captured cleanly into `queue/ats_overflow.jsonl` and skipped as `unavailable_offsite_ats`.
     - **Already Applied**: `"Applied"` indicator → skipped as `already_applied`.
3. **SmartApply Multi-Step Engine (`apply_to_job`)**:
   - Opens the SmartApply URL cleanly in a disposable context tab (`apply_tab`) so search scroll state is preserved, handling both top-level `smartapply.indeed.com` documents and embedded `iframe[src*="smartapply"]` overlays (`_resolve_apply_root`).
   - Walks up to `10` steps:
     1. **Contact Info**: Auto-fills `firstName`, `lastName`, `email`, `phone`, `city`, `country`, URLs from `profile.json`.
     2. **Resume Step**: Selects existing resume radio option or uploads title-matched PDF via `core.common.resumes.select_resume_for_job`.
     3. **Screener Questions**: Fills inputs, `<select>`, `<fieldset>`/`[role="radiogroup"]`, checkboxes, and open-ended essays (`_essay_fallback`), logging any missing required prompts into `answers.json` (`record_unknown`).
     4. **Review & Submit**: Clicks `Continue` / `Review your application` → `Submit your application` only when `--send` is passed, confirming `/post-apply` or `"Your application has been submitted"`.
4. **Anti-Bot & Auth Safety Gates**:
   - `is_blocked(page)` halts immediately on Cloudflare (`"Just a moment"` / Turnstile), `"Verify you are human"`, hCaptcha, or reCAPTCHA.
   - `is_logged_in(page)` checks header auth state and halts cleanly (`login_required`) if Indeed is signed out (`Sign in` -> `secure.indeed.com/auth`). Never bypasses CAPTCHA or OTP challenges.

---

## 2. One-Time Account & Profile Setup

```bash
# 1. Check Indeed login + profile status & upload resume.pdf once signed in
.venv/bin/python scripts/setup_indeed_profile.py

# Or manually open login page in the persistent Chrome window:
.venv/bin/python scripts/setup_login.py --platform indeed
.venv/bin/python scripts/verify_session.py --platform indeed
```

Recommended Indeed Profile settings (matching `profile.json` + `answers.json`):
- **Headline**: `International AI Engineer | Applied AI | Agentic AI | Full-Stack AI | AI Automation`
- **Resume**: `resume.pdf` (auto-selected variants in `resumes/{ai,client,support}/` during SmartApply)
- **Work Preferences**: `Remote`, Target Title `AI Engineer` / `Machine Learning Engineer`, Desired Compensation `$120,000/yr` (`$60/hr`), Willing to relocate / International Remote.

---

## 3. Running Indeed Automation

```bash
# Dry-run 5 AI roles on Indeed (safe, zero submissions)
.venv/bin/python scripts/run.py --platform indeed --max 5

# ASSISTED (default, recommended): fill the entire application, stop at the
# Submit button, leave the tab open for you to review and click.
.venv/bin/python -u scripts/run.py --platform indeed --assisted --target-sent 1

# Daily summary across all platforms
.venv/bin/python scripts/summary.py
```

### Why assisted, not full auto

Indeed's Terms of Service (updated 29 September 2026) prohibit "automation, scripting,
or bots to automate the Indeed Apply process outside of Indeed's official vendors and
tooling", and the Job Seeker Guidelines say "don't use third-party bots or other
automated tools to apply for jobs". The stated ladder is: daily application caps →
service restriction/logout → account disabling or closure. Account closure takes the
saved resume, application history and employer messages with it.

Indeed paused the fully-automatic mode of their own "Apply For Me" tool on
4 August 2026 and now requires review-before-send even for their own automation.

So `--assisted` is the supported mode: the engine does all the work up to the final
click, and a human submits. `--send` still exists and still submits unattended, but it
runs against those terms — use `--assisted` unless you have decided otherwise.

`awaiting_submit` rows in `applications.csv` record every form the engine completed and
handed over. They are not counted as submissions.

---

## 5. Verified DOM facts (2026-12-10)

Measured against a live signed-in session. These are the facts the driver depends on;
re-measure before assuming they still hold.

**Step 1 is `contact-info-module` and it mounts slowly.**
`https://smartapply.indeed.com/beta/indeedapply/form/contact-info-module`. The React SPA
paints its fields roughly **15 seconds** after `domcontentloaded`. A fixed 1.2 s wait made
every step look empty, which is what produced `modal_incomplete_after_submit` for months.
The driver now waits for `input[name="names-first-name"]` explicitly.

**The fields have stable `name` attributes but no `<label>` association:**

| Field | Attribute |
|---|---|
| First name | `name="names-first-name"` |
| Last name | `name="names-last-name"` |
| Phone | `name="phone"` |
| Email | readonly, prefilled from the account |
| Age | `name="age"` |

Label-based resolution returns an empty string for all of them and silently skips the
field, so `_value_for_named_field()` maps the `name` attribute straight to `profile.json`.
Verified values after a run: first name, last name and phone read back from the profile,
with the phone reduced to a single dialable number.

**Country is a hidden native control, not a react-select.**
`<span id="hidden-country-select-label-_r_j_">Select country United States</span>` — it
already defaults to `United States +1`, matching the +1 phone. Do not "fix" it by typing
into it.

**The Continue button appeared not to advance — it was three of our bugs, not a CAPTCHA.**
This doc previously concluded the step transition was gated on a reCAPTCHA token, because the
click registered, the module re-rendered and progress stayed at 14% with `g-recaptcha-response`
empty. That conclusion was wrong and it cost weeks. What was actually happening:

1. **The phone field accumulated.** The module pre-fills contact details, React inputs *append*
   on repeated `fill()`, and the filler skipped any field that already had a value — so
   `+91 …, +971 …, +1 …` was never corrected. The step refused with *"Add a valid phone number
   to continue"* and said nothing else.
2. **The dial code did not match the number.** The selector defaults to the job's country
   (`+44` on a UK role) while the candidate's number is `+91`/`+1`. Validation rejects the phone
   and Continue does nothing at all. The dial code is now derived from the number's own prefix.
3. **None of this was visible in the ledger**, because the submit confirmation lands in the tab
   the wizard opens — so real submissions were recorded as `modal_incomplete_after_submit`.

Fixed, the measured result was **6 of 7 submitted in about 100 seconds**.

An empty `g-recaptcha-response` is consistent with both a real challenge and a click that never
registered, so it is not evidence of a gate. Prove the click landed on a visible, enabled
control — and that the form's own validation passed — before concluding anything about the
platform.

**Consequence for the platform class:** Indeed is `FULL_AUTO`, and so are Glassdoor and
SimplyHired, which run this same wizard behind their own apply buttons. The limit on these
portals is supply, not gating: the remaining inventory routes to employer sites.

Related docs: [docs/PLATFORM_BLUEPRINT_AND_UPGRADES.md](PLATFORM_BLUEPRINT_AND_UPGRADES.md) | [docs/SETUP_AND_CONFIG.md](SETUP_AND_CONFIG.md)
