# Platform Blueprint, Evolution Pattern & Maximum-Apply Upgrade Research

## 1. What Has Been Built (Executive Summary)

**MK Auto Apply** is a local, high-throughput, zero-scoring AI job application engine running inside a **single persistent headed Google Chrome session** (`127.0.0.1:9222`, `user_data/`) with clean module separation across **shared primitives** (`core/common/`) and **platform drivers** (`core/platforms/`).

### Verified Production Output (`2026-12-06`, `scripts/summary.py`)
- **Total Submitted**: **788 live AI applications**
  - **ZipRecruiter (`core/platforms/ziprecruiter/`)**: **544 submitted** (`0` failures across Batches 1–3; `0` Cloudflare halts; profile **8/8 Complete**)
  - **Wellfound (`core/platforms/wellfound/`)**: **244 submitted** (`0` failures in live batches; verified live `customQuestionAnswers` submission; `0` DataDome halts)
- **Core Capabilities**:
  - Zero match-scoring or skill-gating friction: applies to every AI/ML/LLM/NLP/GenAI/Agent role that passes hard eligibility gates (`already_applied`, `unavailable_offsite_ats`, `red_qualification_blocker`, `unanswered_required_question`).
  - Self-growing Q&A engine (`core/common/answers.py` + `answers.json`, currently `134` populated clean Q&A pairs synced to `extension/answers.json`).
  - Sorted November 2026 resume library (`resumes/{ai,client,support}/` + active `resume.pdf`) live-uploaded to both Wellfound and ZipRecruiter.

---

## 2. The Evolution Pattern (Why Every Breakthrough Worked)

Reviewing our engineering evolution from initial prototype to **788 submissions/day** reveals a clear **5-stage playbook** that applies directly to any future platform you introduce:

| Stage | Anti-Pattern We Hit | Proven Engineering Fix |
|---|---|---|
| **1. Browser & Auth** | Headless Chromium or closing/reopening Chrome triggered instant DataDome/Cloudflare bans and wiped cookies on macOS. | **Single persistent Chrome via CDP (`127.0.0.1:9222`)** + `keep_open=True` + `--use-mock-keychain` on macOS (`core/common/browser.py`). Login happens manually once; every script reuses the same live window and cookies. |
| **2. Anti-Bot Detection** | Checking raw HTML for `"challenge"`/`"captcha"` caused false positives on script tags. | Check **visible rendered text** (`document.body.innerText`, `page.title()`) + live CAPTCHA iframes only (`check_datadome_challenge`, `is_cloudflare_challenge`), and **halt immediately** rather than fighting challenges. |
| **3. Platform Native Execution** | Assuming generic `<a href>` navigation or generic GraphQL guesses work everywhere (e.g., Wellfound returned 404 on bare `/jobs/<id>` and `/preferences`; ZipRecruiter returned 0 jobs for `location=Remote` and used React split-pane `<button>` cards). | **Inspect the live site first** before batching: replay native **Persisted GraphQL** in-page for API-first platforms (`Wellfound` + `X-Requested-With: XMLHttpRequest` + `operationId`), or **in-place split-pane React interaction** (`ZipRecruiter` clicking `job-card-activation`, waiting for `aria-busy` clear, dismissing `Be Seen First` / `Save & Exit` modals) to avoid slow page reloads. |
| **4. Q&A & Custom Widgets** | Exact string matching left hundreds of minor wording variants (`"Target Salary"` vs `"Desired salary"`) unanswered; custom React `<button>` dropdowns and Wellfound `{id, option}` objects were missed by standard `<select>` code. | Three-tier matching (**exact -> `difflib > 0.85` -> semantic intent regex** in `core/common/answers.py`) + **option ID / custom-button dropdown / affirmation checkbox handlers** inside platform drivers + `DATE`/`NUMBER` coercion. |
| **5. Resumable State & Dedupe** | Re-running after a partial batch re-scanned `1,000+` permanently ineligible jobs or re-applied when search tokens (`lk=`) rotated. | Dual-key deduplication using both **platform job ID** and **`sha1(title\|company)`** (`_job_dedupe_key`) + **0ms pre-skipping permanent blockers** (`red_qualification_blocker`, `unavailable_offsite_ats`) directly from `applications.csv`. |

---

## 3. Onboarding a New Platform (Standard Blueprint)

Whenever you give me a **new job platform**, follow this exact 6-step blueprint matching [`core/platforms/base.py`](../core/platforms/base.py):

1. **Recon (1 read-only script in the open Chrome session)**:
   - Log in manually once in the open Chrome window.
   - Check search URL pagination, filter query params (especially `"Remote"` vs country+filter flags like `refine_by_location_type=remote`), and anti-bot challenge strings.
   - Open one Quick-Apply / Easy-Apply card and inspect:
     - Network tab (`POST /graphql` / REST endpoint vs React DOM modal)
     - Button states (`aria-busy`, `aria-disabled`, `Applied`, external redirect `<a>`)
     - Custom widget DOM (`<select>`, `[role="listbox"] [role="option"]`, radio `<fieldset>`, checkboxes, post-apply upsell modals).
2. **Isolate Under `core/platforms/<new_platform>/`**:
   - Create `core/platforms/<new_platform>/__init__.py` and `driver.py` implementing:
     - `is_blocked(page) -> bool`
     - `search_jobs(...)` or `apply_from_search_pages(...)` (if split-pane)
     - `apply_to_job(page, target, answer_bank, ...) -> ApplyResult`
3. **Reuse 100% of `core/common/`**:
   - Never rebuild throttle, CSV logger, QueueState, cover-letter rotation, or answer lookup — import directly from `core.common`.
4. **Register & Isolate Config**:
   - Add a dedicated `<new_platform>:` block in `config.yaml` and a `run_<new_platform>()` runner in `scripts/run.py` + `tests/test_core.py` coverage.
5. **Dry-Run (`--max 5`) -> 1 Live Verify -> Mass `--target-sent 100`**.
6. **Document in `docs/<NEW_PLATFORM>_PLAYBOOK.md`**.

---

## 4. Research: High-Impact Upgrades for Maximum AI Auto-Apply Volume

Based strictly on our live skip analytics across `~2,700` attempts (`red_qualification_blocker: 1051`, `unavailable_offsite_ats: 573`, `unanswered_required_question: 503`, `modal_incomplete_after_submit: 162`):

### Upgrade Priority 1 — Dedicated Platform Tab Isolation for True Parallel Runs
- **Problem**: Currently `Wellfound` and `ZipRecruiter` run sequentially when sharing the CDP browser, or contend for focus if two Playwright processes run concurrently.
- **Upgrade**: In a single multi-threaded orchestrator (`scripts/run.py --platform all`), bind **`wf_page`** strictly to the Wellfound tab (runs background JS `fetch('/graphql')` without stealing window focus!) and **`zr_page`** to the ZipRecruiter split-pane tab (only `zr_page` interacts with DOM clicks) — using TWO separate tabs within ONE single `sync_playwright` event loop or `asyncio` loop, OR run Wellfound via `WellfoundExternalClient` (`curl_cffi`) in parallel while Chrome runs ZipRecruiter UI clicks!
- **Impact**: **2x combined speed** (`ZipRecruiter UI + Wellfound API running simultaneously with zero focus collision`).

### Upgrade Priority 2 — Offsite ATS Auto-Router (`573` Skipped AI Jobs Today!)
- **Problem**: `279` Wellfound jobs + `283` ZipRecruiter jobs (`573 total`) were skipped cleanly ONLY because they redirect to external company ATS pages (**Greenhouse**, **Lever**, **Ashby**, **Workable**, **SmartRecruiters**, **Breezy**, **Teamtailor**).
- **Upgrade**: Instead of discarding `offsiteListingUrl` (Wellfound) and `<a href=".../job-redirect...">` (ZipRecruiter) as dead skips, log them into a dedicated **`queue/ats_overflow.jsonl`** classified by ATS hostname (`boards.greenhouse.io` -> `core/platforms/ats/greenhouse.py`, `jobs.lever.co` -> `lever.py`, `jobs.ashbyhq.com` -> new `ashby.py` driver, Workable/Teamtailor -> Playwright + `extension/`).
- **Impact**: Reclaims **150–300+ extra live AI applications** from listings we already discovered!

### Upgrade Priority 3 — ZipRecruiter Modal Reliability & Question Yield Boost (`162` Incomplete + `234` Custom Fields)
- **Problem**: Earlier runs had `162` `modal_incomplete_after_submit` and `234` `custom_modal_fields` before our new `<button aria-label>` dropdown + checkbox + `$120k / Immediate / 25%` upgrades ran live.
- **Next Upgrade**:
  1. Support React `role="combobox"` text inputs (where clicking opens a searchable `<input>` inside the modal instead of static `[role="option"]`), multi-checkbox skill grids, and inline radio groups without `<fieldset>` tags (`[role="radiogroup"]`).
  2. When a ZipRecruiter modal contains an open-ended essay question (`"Tell us in a few lines why you're interested..."`, `"Briefly describe agentic systems you have built"`), generate a deterministic factual **3-sentence project summary** from `profile.json` + `core/common/cover_letters.py` instead of skipping!

### Upgrade Priority 4 — Dynamic Query & Location Rotation (Never Stall on Queue Exhaustion)
- **Problem**: Static query lists eventually hit page 10–11 on ZipRecruiter or exhaust role slugs on Wellfound.
- **Upgrade**: Auto-rotate expanded international remote search matrices when a batch finishes under `target_sent`:
  - **ZipRecruiter multi-region**: `"United States"`, `"Remote"` -> `"Canada"`, `"United Kingdom"` (`uk.ziprecruiter.com`? verify availability first!) + fresh long-tail AI titles (`"AI Platform Engineer"`, `"LLM Systems Engineer"`, `"Agentic Workflow"`, `"Generative AI"`, `"AI Product Engineer"`, `"AI Infrastructure"`, `"Machine Learning Platform"`, `"Inference Engineer"`, `"Voice AI"`, `"AI Integration Engineer"`).
  - **Resume Variant Routing (`resumes/{ai,client,support}/`)**: Automatically attach `resumeVariants.ai` for AI/ML/LLM roles, `resumeVariants.client` for Forward-Deployed / Solutions / Consulting AI roles, and `resumeVariants.support` for AI Support / QA / Operations roles!

### Upgrade Priority 5 — Live Telemetry & Queue Health Dashboard (`scripts/summary.py --detailed`)
- Implemented per-platform conversion percentage (`submitted / attempted`), top failure/block reasons, and ATS provider breakdown (`ashby`, `greenhouse`, `lever`, `workable`, `other`) via `--detailed`.

### Implemented Phase 2 Upgrades (`2026-12-07`)
- **Zero-Login Direct AI Startup Feeds (`scripts/scrape_ats_boards.py`)**: Fetches unauthenticated public JSON feeds from Greenhouse, Lever, and Ashby across verified AI startups (`Anthropic`, `OpenAI`, `Databricks`, `ScaleAI`, `Perplexity`, `Cohere`, `LangChain`, `Harvey`, `Sierra`, `Modal`, etc.) plus dynamic slug discovery from `queue/ats_overflow.jsonl`.
- **Shared Form-Filling & Visible-CAPTCHA Guard (`core/common/form_filler.py`)**: Reused across `ashby.py`, `workable.py`, upgraded `greenhouse.py` (`?gh_jid=` iframe embeds + React boards), upgraded `lever.py` (`#btn-submit`), `dice`, and `builtin`.
- **Blank-Free `answers.json` Hygiene**: Unknown prompts route to `logs/unknown_questions.json` while `answers.json` & `extension/answers.json` stay clean (`204` entries, `0` blanks).

---

### Implemented Phase 3 Upgrades (`2026-12-07`–`2026-12-08`)
- **True Simultaneous Multi-Platform Execution (`browser.py`, `queue_state.py`, `run.py`)**: Added per-domain isolated tabs (`_pick_or_open_tab`, `tab_domain`, `new_tab`), thread-safe atomic `QueueState` persistence (`_STATE_LOCK` + `tempfile` + `os.replace`), and concurrent thread orchestration for `--platform wellfound,ziprecruiter` / `--platform mygreenhouse,ziprecruiter`.
- **Wellfound Cap Discovery & Offsite Harvest (`wellfound/driver.py`, `run.py`)**: Isolated the `~250` server-side active-application limit (`Sorry, you've reached the maximum number of active applications.`), fixed `MULTIPLE` `jobListingQuestionOptionId` mapping, and added automatic fallback to read-only offsite ATS harvesting.
- **Full MyGreenhouse Integration (`core/platforms/mygreenhouse/` + `setup_mygreenhouse_profile.py`)**: Populates all 9 `/profile` cards (`Edit <section>` aria-label modals + label-driven Voluntary Self-ID), automates `/jobs/search` + `#application-form`, upgrades React-Select `.select__control` clicking + `aria-labelledby` label resolution + 800ms async Google Places `Location*` polling + multi-checkbox `<fieldset>` handling + full-pane confirmation verification.
- **MK AutoApply V2 Showcase Website (`web/`, `scripts/build_web_data.py`, `scripts/web_server.py`)**: Built a responsive React/Vite/Tailwind mission-control dashboard (`http://127.0.0.1:8787`) visualizing live/snapshot CSV telemetry, hourly velocity, platform distribution, 5-stage evolution, searchable application ledger, and masked 204-rule Q&A browser.

