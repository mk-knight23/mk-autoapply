# Architecture

MK AutoApply is a single-process Python orchestrator that drives your own persistent,
logged-in Chrome over CDP and runs platform-specific drivers against job boards and
employer ATS forms. Nothing is hosted; all state is local files.

```
                    ┌──────────────────────────────────────────────────────────┐
   profile.json     │                   scripts/run.py                          │
   answers.json     │  CLI → config → profile gate → workers → ledger/summary   │
   config.yaml      └───────┬──────────────────────┬──────────────────┬───────┘
                            │                      │                  │
                   ┌────────▼────────┐   ┌─────────▼────────┐  ┌──────▼───────┐
                   │ core/profile/   │   │ core/common/     │  │ core/platforms│
                   │ payload → adapter│  │ browser (CDP)    │  │ portal drivers│
                   │ verify/populate │   │ form_filler      │  │ ATS drivers   │
                   │ gate + status   │   │ answers engine   │  │ discovery     │
                   └────────┬────────┘   │ guards/evidence  │  └──────┬───────┘
                            │            │ throttle/queue   │         │
                            ▼            └─────────┬────────┘         ▼
                   logs/profile_status.json         │            applications.csv
                                                    ▼
                                    Chrome 127.0.0.1:9222 (user_data/)
```

## Components

### 1. Orchestrator — `scripts/run.py`
- Parses CLI flags (`--platform`, `--limit`, `--send`, `--assisted`, `--profile-only`,
  `--skip-profile-check`, `--version`, …), loads `config.yaml`.
- Runs the **profile-first gate** per selected platform before dispatch
  (`core/profile/gate.py`): a platform whose profile is not `ready` is skipped unless
  `--skip-profile-check` is passed.
- Runs independent platform workers with per-platform throttles, transactional
  `.ats_run.lock` for ATS runs, `STOP`/`PAUSE` files, heartbeats, and retry policy
  (expired postings and ambiguous submissions are never retried).
- Appends every attempt to `applications.csv` via `core/common/logger.py`.

### 2. Browser layer — `core/common/browser.py`
- One shared persistent headed Chrome on `127.0.0.1:9222` with profile `user_data/`.
- Context manager hands each worker its own tab; navigation uses `goto_with_retry`;
  closed-tab / `TargetClosedError` recovery is per tab, never a browser restart.
- Session health checks (`session_is_alive`) feed login-wall detection.

### 3. Form engine — `core/common/form_filler.py`
Single shared filler used by every driver: text inputs, textareas, native selects,
searchable dropdowns / react-select comboboxes (keyboard pick with verified values),
radio groups, checkbox groups, file uploads, date/number fields, multi-step wizards,
conditional questions, iframe-embedded forms (Greenhouse), required-field detection,
expired-posting detection.

### 4. Screening answer engine — `core/common/answers.py` + `answers.json`
Three tiers: exact/normalised match on the curated bank (`answers.json`), fuzzy matching,
and intent rules (`resolve_field_answer`) for reworded families (work authorization,
sponsorship, notice period, education level, country context, etc.). Unresolved questions
are logged to `logs/unknown_questions.json` and proposed via `scripts/ops/answer_gaps.py`.
Legal attestations and self-identification are never guessed.

### 5. Platform drivers — `core/platforms/`
| Ecosystem | Module | Notes |
|---|---|---|
| Wellfound | `wellfound/` | API-backed job list + in-app apply; active-application cap respected |
| Indeed | `indeed/` | Regional hosts (`indeed_regions`), SmartApply wizard |
| ZipRecruiter | `ziprecruiter/` | Split-pane search, application modal, custom questions |
| SimplyHired | `simplyhired/` | Discovery + Indeed handoff; canonical dedupe |
| HiringCafe | `hiringcafe/` | Discovery / ATS destination routing |
| Google Jobs | — | No authorized automated interface; manual import path only |
| Greenhouse / MyGreenhouse | `ats/greenhouse.py`, `mygreenhouse/` | Public board feeds, dynamic questions, `grnh.se` |
| Lever | `ats/lever.py` | `jobs.lever.co` postings + form |
| Ashby | `ats/ashby.py` | `jobs.ashbyhq.com` postings + form |
| Legacy (not in primary campaign) | `dice/`, `builtin/`, `linkedin/`, `ats/workable.py`, `teamtailor/`, `aggregator/`, `ats_secondary/` | Kept for reference; disabled from the primary campaign |

Shared ATS routing/overflow lives in `core/platforms/ats/overflow.py`; portal handoff in
`core/platforms/portal_handoff.py`.

### 6. Profile-first subsystem — `core/profile/`
- `payload.py` — canonical facts built from `profile.json` + `answers.json`; `fingerprint()`.
- `adapters.py` — `verify(page, payload)` → `ProfileStatus`; `populate(page, payload, send)`
  fills only empty fields and saves. Adapters: Wellfound, ZipRecruiter, Indeed,
  MyGreenhouse, Glassdoor/SimplyHired alias, Dice/LinkedIn/BuiltIn session checks.
- `gate.py` — `ensure_platform_profile()`: verify → populate (if missing or facts changed
  and `--send`) → re-verify → record `logs/profile_status.json`.

### 7. Discovery & queues
`scripts/scrape/` and `core/platforms/*/discovery` populate `queue/*.jsonl` and
`queue_state.json`; the orchestrator drains platform queues with checkpoints.

### 8. Evidence & ledger
- `applications.csv` — append-only ledger: `timestamp,platform,job_id,title,company,url,status,reason,application_id`.
  `submitted` is recorded only with confirmation evidence (`core/common/evidence.py`).
- `logs/` — run logs, health logs, unknown questions, profile status.
- `core/common/guards.py` — region/eligibility/quality guards that protect against
  unusable or ineligible vacancies.

### 9. Website — `web/` + `scripts/web/build_web_data.py`
React + Vite showcase built from a sanitized aggregate snapshot of the ledger and answer
bank (PII masked by question keyword and value shape). Deployed to GitHub Pages.

### 10. Browser extension — `extension/`
Optional legacy MV3 form-fill helper that mirrors `answers.json`. Not part of the live
apply path.

## Data files (local, gitignored)

| File | Purpose |
|---|---|
| `profile.json` | Candidate identity, links, work history summary |
| `answers.json` | Approved screening answer bank (flat map) |
| `config.yaml` | Platforms, search queries, board lists, throttles, regional hosts |
| `applications.csv` | Append-only application ledger |
| `queue/*.jsonl`, `queue_state.json` | Discovery queues and checkpoints |
| `logs/profile_status.json` | Per-platform profile status + payload fingerprint |
| `logs/unknown_questions.json` | Unresolved screening questions for review |
| `STOP` / `PAUSE` | Operational kill switch / pause control |
| `.ats_run.lock` | Serialises ATS workers |

## Runtime controls

- **Dry-run is the default** — `--send` is required to submit.
- **`--assisted`** fills the form and stops before Submit for a human click.
- **STOP** file halts all runs; **PAUSE** file pauses between applications.
- **Retry policy** — `captcha`, `email_verification`, `antibot`, `no_confirmation`,
  `unknown_result`, `expired_posting` are never retried; blank-required skips retry only
  if the question label is answerable; validation failures retry at most twice.

## Testing

`tests/` is a unittest suite (96 tests) covering the answer engine, form filler rules,
expired-posting detection, retry gating, profile-first gate, eligibility guards, website
snapshot privacy and web showcase data. No browser is required for the suite. CI:
`.github/workflows/ci.yml`.
