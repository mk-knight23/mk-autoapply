![mk-autoapply — project banner](assets/banner.svg)

# MK AutoApply

**A modular, self-hosted job-application engine.** It drives your own logged-in Chrome,
fills real application forms, answers screening questions from a curated bank, submits, and
records proof — across job boards and employer ATS platforms.

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Playwright](https://img.shields.io/badge/Playwright-CDP-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/)
[![Tests](https://img.shields.io/badge/tests-unittest-informational)](tests/)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.0.64-success)](CHANGELOG.md)

> Reference deployment: **3,200+ confirmed submissions**, 502-rule answer bank, 309-test
> suite (including 18 Playwright Chromium integration tests), mandatory one-company = one-application
> guard + requisition-level duplicate prevention.
> Every number comes from an append-only ledger, not a marketing page.

**Live showcase:** https://mk-knight23.github.io/mk-autoapply/ — gold & sky-blue telemetry
console built straight from `applications.csv` (snapshot refreshed 2026-12-30).

**Version:** `v1.0.52` — recovery release: ruff/mypy clean, centralized hold controls re-checked before submit, stricter submission evidence (see CHANGELOG). Authoritative source:
the repo-root [`VERSION`](VERSION); parity checked by
`scripts/ops/version_sync.py --check`. Release history: [`CHANGELOG.md`](CHANGELOG.md) ·
process: [`docs/RELEASE_PROCESS.md`](docs/RELEASE_PROCESS.md).

![Showcase site](assets/screenshots/showcase-today.png)

For offline comparison of saved Greenhouse, Lever and Ashby listings, see the [discovery preview](docs/DISCOVERY_PREVIEW.md) and [AUTOJOB pilot](docs/AUTOJOB_PREVIEW.md). The [evidence workflow](docs/EVIDENCE_PREVIEW.md) links scoped Handler exports to application records for the [private dashboard](docs/PRIVATE_DASHBOARD.md). The dashboard also supports private tasks, approved document excerpts, AUTOJOB source totals and [remote platform research](docs/PRIVATE_DASHBOARD.md#remote-research).

<details>
<summary><b>More screenshots</b> — platforms, ledger, answer bank</summary>

| Platforms | Ledger | Q&A & Config |
|---|---|---|
| ![](assets/screenshots/showcase-platforms.png) | ![](assets/screenshots/showcase-ledger.png) | ![](assets/screenshots/showcase-answers.png) |

</details>

**Demo video:** [`media/demo-16x9.mp4`](media/demo-16x9.mp4) (16:9 walkthrough) ·
[`media/demo-vertical.mp4`](media/demo-vertical.mp4) (9:16 short-form)

---

## Why another auto-apply tool

Most bots are one-platform scripts that break the first time a form changes. This one is
built the other way round:

- **One browser, one session.** A single persistent headed Chrome over CDP; you log in once
  and every driver shares that session.
- **Drivers, not forks.** Every platform implements the same contract, so one fix in the
  shared form filler lifts all of them.
- **Proof or it didn't happen.** A row is `submitted` only when the platform confirms it.
  "Clicked submit and hoped" records as `unknown`, never as success.
- **Never fabricate.** Answers come from your own bank and profile. Self-identification
  questions are never invented; unanswered prompts are logged, not guessed.
- **Never bypass a CAPTCHA.** A challenge halts that job and moves on.

---

## Capabilities

| Capability | Where |
|---|---|
| Multi-platform applying | `core/platforms/` — ZipRecruiter, MyGreenhouse, Wellfound, Indeed, Greenhouse, Lever, Ashby, Workable, Teamtailor, SmartRecruiters |
| Screening questions | `core/common/answers.py` — exact → fuzzy (difflib > 0.85) → intent families |
| Resume selection | `core/common/resumes.py` — per-role variants by job title |
| Deduplication | `(platform, job_id)` ledger + requisition-level guard (`core/common/company_guard.py`: canonical URL, ATS requisition id, normalised company+title) + atomic `.ats_run.lock` |
| Crash recovery | `scripts/ops/supervise.py` — restarts until the target is met |
| Discovery | Indeed GraphQL, SimplyHired `__NEXT_DATA__`, Greenhouse/Lever/Ashby board APIs |
| Observability | CSV ledger + gold/sky-blue React showcase with a live API |
| Answer-gap inbox | `scripts/ops/answer_gaps.py` — ranks every blank/unanswered screening question from the ledger + unknown bank, flags the ones the answer bank already covers |
| Direct Career Apply | `core/direct/` — resolves offsite/employer application pages (Indeed, Wellfound/ZipRecruiter overflow), detects 18 ATS vendors, exact-matches the vacancy, applies via Greenhouse/Lever/Ashby/Workable/Teamtailor/SmartRecruiters or the generic form handler; see `docs/DIRECT_CAREER_APPLY.md` |
| Eligibility scan | `core/common/eligibility.py` — reads sponsorship / citizenship / clearance language from the posting; logs to `logs/eligibility_scan.jsonl` (opt-in skip via `MK_ELIGIBILITY_SKIP=1`) |
| Protected-question guards | `core/common/guards.py` — self-ID, work auth, salary, consent, legal and export-control questions are answered only from the curated bank or a deterministic rule, never fuzzy-matched or written as prose |
| Submission evidence | `core/common/evidence.py` — screenshot + index row per confirmed submission (`logs/evidence/`) |
| ATS plugin specs | `docs/ATS_SPECS.md` — one capability sheet per driver (discovery, URL shapes, form quirks, confirmation) |
| Product boundary | `docs/PRODUCT_BOUNDARIES.md` — AutoApply is Product 01 (discover → fill → apply → verify, owns the application ledger). Post-application recruitment email belongs to the separate **MK Gmail Handler** product and is deliberately out of scope here. |
| Profile-first gate | `core/profile/` — canonical profile payload, per-platform profile adapters (Wellfound, ZipRecruiter, Indeed, MyGreenhouse), `scripts/ops/profile_setup.py`, `logs/profile_status.json`; `run.py` refuses to apply on a platform whose profile is not verified |
| Version sync & CI | `VERSION` (authoritative) · `scripts/ops/version_sync.py --check/--sync/--bump` · `.github/workflows/ci.yml` (tests, version parity, web build, secrets guard) |
| Multi-candidate management | `core/candidates/` — `CandidateContext`, SQLite `registry.sqlite`, candidate workspaces, `--candidate` CLI & private `/dashboard` API. Non-owner live runs are blocked pending verification; migration rollback and full isolation are not production-ready ([`docs/MULTI_CANDIDATE.md`](docs/MULTI_CANDIDATE.md)). |

---

## Architecture

```
                    ┌──────────────────────────────┐
                    │  Chrome (persistent, CDP)    │
                    │  user_data/ · 127.0.0.1:9222 │
                    └───────────────┬──────────────┘
                                    │
   ┌────────────────────────────────┼─────────────────────────────────┐
   │                                │                                 │
┌──▼───────────┐            ┌───────▼────────┐               ┌────────▼────────┐
│  Discovery   │            │   Drivers      │               │  Intelligence   │
│  Indeed API  │──queue────▶│  ziprecruiter  │◀──answers─────│ answer engine   │
│  SimplyHired │            │  mygreenhouse  │               │ eligibility     │
│  ATS boards  │            │  wellfound     │               │ resume selector │
└──────────────┘            │  indeed        │               │ trap detector   │
                            │  greenhouse    │               └─────────────────┘
                            │  lever / ashby │
                            └───────┬────────┘
                                    │ confirmation only
                            ┌───────▼────────┐
                            │ applications.  │
                            │ csv (ledger)   │──▶ web showcase
                            └────────────────┘
```

---

## Quickstart

```bash
git clone https://github.com/<you>/mk-autoapply.git
cd mk-autoapply
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium

cp config.example.yaml   config.yaml
cp profile.example.json  profile.json
cp answers.example.json  answers.json

python scripts/start_chrome.py      # log into the boards once, in that window

python scripts/ops/profile_setup.py --verify-only                          # check every platform profile
python scripts/ops/profile_setup.py --send                                 # populate missing profile facts (profile-first)
python scripts/run.py --platform ziprecruiter --limit 3                    # dry run
python scripts/ops/supervise.py --platform ziprecruiter --target 25        # live, supervised
```

Everything is dry-run unless `--send` is passed. Batch runs report the dry-run status `dry_run`;
a direct `apply_to_job(..., send=False)` call on Indeed/LinkedIn returns `ready` instead (the
runner normalises it). **Profile first — continuously:** every run verifies the platform profile and, whenever `profile.json` / `answers.json` changed since the last sync, upgrades the profile on each platform before any application runs. A platform whose profile is not ready is skipped unless you pass `--skip-profile-check`. Details: **[docs/PROFILE_FIRST.md](docs/PROFILE_FIRST.md)**.
Full guide: **[docs/SETUP_AND_CONFIG.md](docs/SETUP_AND_CONFIG.md)** · Runbook: **[docs/OPERATIONS.md](docs/OPERATIONS.md)** · Architecture: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** · Roadmap: **[docs/ROADMAP.md](docs/ROADMAP.md)** · Release process: **[docs/RELEASE_PROCESS.md](docs/RELEASE_PROCESS.md)** · ATS specs: **[docs/ATS_SPECS.md](docs/ATS_SPECS.md)** · Product boundaries: **[docs/PRODUCT_BOUNDARIES.md](docs/PRODUCT_BOUNDARIES.md)**

---

## Platform support (measured, not claimed)

| Platform | Status | Reality |
|---|---|---|
| ZipRecruiter | ✅ Production | highest volume; rate-limits after ~300/day |
| MyGreenhouse | ✅ Production | native applications inside `my.greenhouse.io` |
| Greenhouse (direct) | ✅ Production | validation errors name every missing answer |
| Glassdoor | ✅ Production | 24 of 25 in GB, zero failures — ten markets configured |
| Indeed | ✅ Production | wizard fully drivable; **on-platform inventory exhausted** (offsite-only) |
| Lever / Ashby | ✅ Production | differential confirmation (fresh wording or confirmation path); Ashby has 14 confirmation tests, 24 live submits observed |
| Workable / Teamtailor / SmartRecruiters | ⚠️ Partial | form prep, validation & confirmation baseline wired (Chromium fixtures); live portals pending |
| Wellfound | ⛔ Capped | 275 active applications per account; no résumé upload, no screenshot evidence (GraphQL state only) |
| SimplyHired | ⚠️ Duplicate | listings resolve to Indeed jobs already submitted |
| Dice / Built In | ⚠️ Implemented, unverified | drivers exist (Easy Apply fill/submit/confirm); no tests, no live evidence yet |

**Indeed, Glassdoor and SimplyHired are one engine.** Glassdoor Easy Apply runs Indeed's
wizard in a nested tab; SimplyHired's One Touch Apply hands off during the click. They are
routing problems (`core/platforms/portal_handoff.py`), not three drivers.

Histograms and root causes: **[docs/PLATFORM_STATUS.md](docs/PLATFORM_STATUS.md)** · portal
mechanics: **[docs/GLOBAL_PORTALS.md](docs/GLOBAL_PORTALS.md)**

---

## Six rules that prevent damage

Each exists because breaking it cost real applications.

1. **One ATS run at a time.** `.ats_run.lock` is claimed with `O_CREAT|O_EXCL` and released only
   by the process that owns it. A check-then-write lock is a race: two runs launched in the same
   second both pass and both apply.
2. **`STOP` halts everything.** `touch STOP`; every loop exits at its next check.
3. **Never call `browser.close()` on a CDP attach.** It terminates the shared Chrome and kills
   every concurrent run.
4. **An unconfirmable submit is never retried.** `captcha_after_submit`, `ashby_no_confirmation`
   and friends are recorded as ambiguous and excluded permanently.
5. **Never run multi-platform alongside single-platform runs.** Two runners on one board each
   snapshot "already applied" at start and double-apply.
6. **Never launch several runners from one shell loop.** They share a process group; killing one
   takes the rest down silently.

---

## Never-skip mode, and its limit

`MK_NEVER_SKIP=1` (or `supervise.py --never-skip`) fills a required free-text field with **"N/A"**
so the application still submits. It is deliberately **not** applied to yes/no, clearance,
degree, salary or self-identification questions: inventing those is fraud, and one wrong
attestation costs more than the application it buys.

---

## Lessons from the incident log

**Duplicate application.** Two overlapping runs submitted the same role 94 s apart. Fixed with
the atomic run lock.

**116 jobs lost to a closed browser.** `browser.close()` on a CDP connection terminates Chrome.

**Every required yes/no silently unanswered.** The filler searched a global `[role="option"]`
list dominated by a 246-country phone picker — the root cause of 5,113 skips. Fixed by scoping
to the open menu.

**Chrome with zero tabs refuses Playwright.** Attach fails with *Browser context management is
not supported*. Open `about:blank` first.

**Lock deleted by the wrong process.** `atexit` unlinked unconditionally, so a dying run removed
the lock protecting a live batch. Release now checks the file still holds its own pid.

**Answers present but unused.** Question text arrives with trailing `\r`, asterisks and helper
sentences, so exact lookup missed keys already in the bank. Normalising first took a batch from
2 submissions per 10 attempts to 24 per 196.

**A cookie banner stopped 15 attempts.** A generic consent dialog intercepted every click; the
handler only knew one vendor's ids. Matching consent buttons by label fixed it.

**react-select inside a tall iframe never opened.** Greenhouse embeds never satisfy Playwright's
"element is stable" check, so pointer clicks timed out and synthetic mouse events were ignored.
The keyboard path (focus → ArrowDown → option → Enter) selects the option reliably; every
embedded board's required questions went from blank to answered.

**Chrome autofill concatenated the first name.** Focusing `#first_name` prefilled `KAZI`, so
`fill("Kazi")` left `KAZIKazi` and the submit failed validation. Text fills now read the value
back and retry with keystrokes.

**A fabricated residence.** "What U.S State do you currently reside in?" fuzzy-matched the
bank's "Do you reside in Poland? → No", then the picker clicked option one: `Illinois`. State and
country pickers now resolve to `Outside US (India)` or stay blank; no arbitrary option is chosen.

**Placeholder cover letters.** Essays read "Hi your team team — I'm your name … Portfolio: your
portfolio URL". `generate()` now fills candidate fields from `profile.json`.

**One browser restart logged 76 failures.** The shared Chrome was closed while a run was
mid-queue; every remaining vacancy failed instantly with `Target page… has been closed`. The
runner now stops on that condition and leaves the vacancies pending (nothing was submitted).

**Expired postings looked like driver bugs.** Closed Greenhouse/Lever/Ashby links were recorded
as `no_submit_button`. `is_expired_posting()` now detects closed-posting pages and records
`expired_posting`, excluded permanently from retries.

---

## Known limitations

- **Greenhouse `School*` autocomplete** — fixed option list; your institution may not exist.
- **Essay questions** — a filler cannot answer these honestly; they are logged for you.
- **Wellfound** is hard-capped per account; it clears as old applications age out.
- **Indeed SmartApply** is reCAPTCHA-gated on step transitions; use `--assisted`.
- **Anti-bot honeypots** ("solve for X: 1 + X = 3") are detected and skipped.
- **Custom career sites** (JS routers, not ATS forms) often have no submit control to find;
  expired `gh_jid` links among them are now detected as `expired_posting`.
- **Export-control / sanctions checkbox declarations** (e.g. Databricks) are deliberately left
  to a human — legal attestations are never auto-answered.
- **ZipRecruiter combobox-button questions** — 130 recent skips come from a modal control shape
  that is still not committed reliably; unresolved ones now write a DOM diagnostic to
  `logs/zr_modal_dump.json`.

---

## Safety & legal

This automates **your own** job search with **your own** accounts. You are responsible for
complying with each site's terms. The project deliberately does **not**:

- solve or bypass CAPTCHAs, DataDome, Cloudflare or any anti-bot gate;
- create accounts or evade rate limits;
- invent qualifications, employers, or self-identification answers.

If a platform rate-limits you, stop — that is a signal, not an obstacle. See [SECURITY.md](SECURITY.md).

---

## Repository layout

```
core/        drivers, form filler, answer engine, queue, throttle, geo, profile-first gate
scripts/     run.py, ops/ (profile_setup, supervise, version_sync, answer_gaps), scrapers, setup, web
web/         React showcase (Vite) + live telemetry API + SEO metadata
tests/       unittest suite (245 unit + 15 Playwright browser integration tests)
docs/        boundaries, architecture, operations, playbooks, roadmap, release process
extension/   MV3 helper extension
assets/      screenshots and media
.github/     CI workflows (tests, version parity, website build, secrets guard)
```

---

## Contributing

PRs welcome — especially **new platform drivers** and **answer-bank intent families**.
Read [CONTRIBUTING.md](CONTRIBUTING.md) first: it defines the driver contract and the two
non-negotiable rules (no CAPTCHA bypass, no fabricated answers).

## License

[MIT](LICENSE) — use it, fork it, ship it.
