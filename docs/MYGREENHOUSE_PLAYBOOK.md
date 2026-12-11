# MyGreenhouse Playbook (`core/platforms/mygreenhouse/`)

Centralized candidate portal (**https://my.greenhouse.io**) automation running inside the single persistent headed Chrome session (`127.0.0.1:9222`, `user_data/`), reusing 100% of `core/common/` (`answers.py`, `form_filler.py`, `resumes.py`, `cover_letters.py`, `logger.py`, `queue_state.py`, `throttle.py`).

---

## 1. Platform Mechanics & Verified Live DOM (`2026-12-08`)

1. **Navigation & Session Auth**:
   - Home Dashboard: `https://my.greenhouse.io/dashboard`
   - Candidate Profile: `https://my.greenhouse.io/profile`
   - Active Applications Tracker: `https://my.greenhouse.io/applications` (displays live `Active (N)` submitted applications + monthly `Dream Job` boost)
   - AI Job Search: `https://my.greenhouse.io/jobs/search`
   - Login/Auth uses passwordless email OTP, Google, Apple, or LinkedIn SSO inside persistent `user_data/`.
2. **Search & Pagination (`/jobs/search`)**:
   - Verified URL pattern:
     - `https://my.greenhouse.io/jobs/search?query=AI+Engineer&work_type[]=remote&page=2`
   - Work type query parameter supports `remote`, `hybrid`, `in_person` (runner automatically falls back across all work types after remote pages complete).
   - Loads `12` job cards per page (`a[href^="/jobs/<company_slug>/<job_id>"]`), supporting both direct `&page=N` URL pagination and `"Loading..."` scroll loading.
3. **In-Portal Application Form (`#application-form`) & Verified Research Fixes**:
   - Clicking `Apply` on `https://my.greenhouse.io/jobs/<company_slug>/<job_id>` opens `<form id="application-form" class="application--form">` directly inside `my.greenhouse.io` (pre-populated from `/profile`).
   - Standard controls: `#first_name`, `#last_name`, `#email`, country button (`aria-label="Selected country"`), `#phone`, `#resume` (`input[type="file"]`), optional `#cover_letter` (`Enter manually`), custom `question_*` / React-Select `input[id^="react-select-"]`, `button[type="submit"]:has-text("Submit application")`.
   - **Critical Engineering Fixes Discovered During Live Runs**:
     - **Form Scoping**: Scope `fill_form_fields` strictly to `form#application-form` so top search bar inputs (`Search for a job title` / top location `react-select-2-input`) are never modified.
     - **React-Select Menu Trigger & Labels**: Labels live on `<label id="...-label">` referenced via `aria-labelledby` inside `.select__container` (not `for="react-select-*"`). Clicking ancestor `.select__control` triggers React-Select's `onMouseDown` reliably (clicking tiny 2px `<input>` often fails to open options).
     - **Async Google Places `Location*`**: Greenhouse `Location*` autocomplete takes **800ms–1200ms** after typing (`Mumbai`) before `[role="option"]` renders; `form_filler.py` polls up to `2000ms` (`8 x 250ms`).
     - **Multi-Checkbox `<fieldset>` Groups**: Questions like `"Would you like to opt out of AI-powered Talent Matching? *"` and `"receive updates"` use `<fieldset id="question_...[]">` checkboxes — handled via dedicated Step 5c matching ONE option cleanly instead of checking all required boxes.
     - **Split-Pane Confirmation Detection**: `my.greenhouse.io` keeps left job-cards in the first `3,000` chars of `body.innerText`, so checking only `[:3000]` missed real submissions that appeared in `/applications`. Driver now scans full `[:18000]` text + `form#application-form` detachment + `Applied · Just now`.
     - **Honest US-Only & Geo-Restricted Skips**: Listings requiring US state-only `Working location*` (e.g., `AZ`, `CA`), US employment authorization without sponsorship, or Montreal/Toronto residency skip cleanly rather than submitting inaccurate answers.
4. **Profile Sections (`/profile` — All 9 Cards Automated)**:
   - Open deterministically via `button[aria-label="Edit <section>"]` (`Edit about you`, `Edit employment`, `Edit education`, `Edit skills`, `Edit resume`, `Edit contact info`, `Edit online profiles`, `Edit work preferences`, `Edit voluntary self-identification`).
   - **Dynamic Race Field Discovery**: Selecting `No` on `"Are you Hispanic or Latino?"` dynamically inserts `"Race"` (`Asian`) above `"Veteran status"` and `"Disability status"`, handled by label-driven multi-pass matching.

---

## 2. Profile Setup & Session Verification

```bash
# Sync MyGreenhouse /profile fields & upload resume.pdf from profile.json
.venv/bin/python scripts/setup_mygreenhouse_profile.py

# Check or establish login if signed out
.venv/bin/python scripts/setup_login.py --platform mygreenhouse
.venv/bin/python scripts/verify_session.py --platform mygreenhouse
```

---

## 3. Running MyGreenhouse AI Mass Apply

```bash
# Dry-run 5 AI roles safely (--send omitted)
.venv/bin/python -u scripts/run.py --platform mygreenhouse --max 5

# Live mass apply target 100/200 AI roles
.venv/bin/python -u scripts/run.py --platform mygreenhouse --send --target-sent 100

# Simultaneous execution alongside ZipRecruiter
.venv/bin/python -u scripts/run.py --platform mygreenhouse,ziprecruiter --send --target-sent 100
```

Related docs: [docs/PLATFORM_BLUEPRINT_AND_UPGRADES.md](PLATFORM_BLUEPRINT_AND_UPGRADES.md) | [docs/ATS_AND_BOARDS_PLAYBOOK.md](ATS_AND_BOARDS_PLAYBOOK.md)
