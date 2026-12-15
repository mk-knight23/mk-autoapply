# QA Report — MK Auto Apply

## Synchronized baseline v1.0.0 — 2026-12-15

- `python -m unittest discover -s tests`: **96/96 pass**.
- `python scripts/ops/version_sync.py --check`: **version OK: 1.0.0**.
- `cd web && VITE_BASE=/mk-autoapply/ npm run build`: **pass** (SEO head, Open Graph /
  Twitter cards, JSON-LD `SoftwareApplication`, `robots.txt`, `sitemap.xml`, `og-image.png`).
- `python scripts/web/build_web_data.py`: snapshot refreshed — **2,802 submitted** across
  **21,595 logged events**, 496 answer-bank rules, 96 unit tests, 1,369 companies.
- Secret scan: no private files tracked (`profile.json`, `answers.json`,
  `applications.csv`, `resumes/`, `user_data/`, `logs/`, `config.yaml` are gitignored).
- CI workflow added: `.github/workflows/ci.yml` (tests + version parity, web build, secrets guard).
- Profile-first gate live-verified: wellfound, ziprecruiter, indeed, mygreenhouse → ready.
- Sections below are historical QA notes from the pre-baseline `2.x` series.

## Historical verification — 2026-12-15 (v2.1.6, pre-baseline)

- `python -m unittest discover -s tests`: **67/67 pass** (was 60 at v2.1.5; +7 tests covering
  react-select option helpers, the ATS browser-closed guard, the expired-posting detector,
  truthful eligibility rules, the retry gate for blank required fields, and profile-grounded
  cover letters).
- `cd web && VITE_BASE=/mk-autoapply/ npm run build`: **pass** (`vite v8.4.1`, 2219 modules,
  gold + sky-blue theme, `web/dist/index.html` references `/mk-autoapply/assets/*`).
- `python scripts/web/build_web_data.py`: snapshot refreshed — **2,802 submitted** across
  **21,595 logged events**, 496 answer-bank rules, 67 unit tests, 1,369 unique companies.
- Ledger at 2026-12-15 12:09 IST: submitted 2,802 · skipped 16,956 · failed 1,792 ·
  dry_run 41 · blocked 4 (21,595 rows). Today (12-15): 76 submitted.

### Live ATS runs on 2026-12-15 (direct Greenhouse/Lever/Ashby/Workable queue)

| Window (IST) | Code | Submitted | Skipped | Failed | Note |
|---|---|---:|---:|---:|---|
| 11:03–11:29 | pre-2.1.6 | 13 | 7 | 55 | embedded react-select blanks, autofill corruption, `Degree*` ×17 |
| 11:29–11:54 | 2.1.6 part 1 | 8 | 61 | 9 | keyboard pick, verified fill, expired postings |
| 11:54–11:58 | + Ashby pre-submit check | 3 | 8 | 3 | failures: Ashby generic validation only |
| 11:59–12:02 | 2.1.6 final (stopped for deploy) | 2 | 21 | 3 | skips are named blank required questions |

### Fixes verified on live pages

- Pinterest (Greenhouse embed): all 13 fields filled (was `First Name*` validation failure).
- Meridial Greenhouse board: 17 `Degree*` failures now fill and reach submit.
- Nebius custom Greenhouse embed: `Select your city` resolved via `(required)` label cleanup.
- Verkada Greenhouse / Spotify Lever / Cohere Ashby closed postings: detected as `expired_posting`.
- Notion Ashby: generic "Your form needs corrections" replaced by the exact blank question.

Sections below are the historical 2026-12-08 snapshot and are kept for the incident record.

Date: 2026-12-08

---

## 1. Upgraded Architecture & Verification Coverage

- **Simultaneous Multi-Platform Execution (`browser.py`, `queue_state.py`, `run.py`)**:
  - Isolated per-platform Chrome CDP tabs (`tab_domain` / `new_tab` with `_CDP_LOCK`), thread-safe atomic `QueueState` writes (`_STATE_LOCK` + `tempfile` + `os.replace`), staggered OS subprocess workers (`subprocess.Popen`) when running multi-platform batches (`--platform mygreenhouse,ziprecruiter,wellfound`), and retry + clean `navigation_error` resilience in MyGreenhouse.
- **MyGreenhouse Platform Suite (`core/platforms/mygreenhouse/` + `scripts/setup_mygreenhouse_profile.py`)**:
  - All `9/9` sections on `https://my.greenhouse.io/profile` populated & verified (`About you`, `Employment` with Independent AI + Wipro, `Education`, `12` `Skills`, `resume.pdf`, `Contact info`, all `4` `Online profiles`, `Work preferences`, and label-driven `Voluntary self-identification` including dynamically revealed `Race: Asian`).
  - Scoped `form#application-form` automation with `.select__control` React-Select opening, `aria-labelledby` + `.select__container` label resolution, `800ms–2000ms` async Google Places polling (`Location*`), `<fieldset>` multi-checkbox handling (`Opt-out AI -> No`, `Updates -> Email`), and full-pane `[:18000]` confirmation checking verified against `/applications`.
- **Showcase Website (`web/`, `scripts/build_web_data.py`, `scripts/web_server.py`)**:
  - Responsive React + Vite + Tailwind showcase app (`web/dist/`) + live Python HTTP/JSON server (`http://127.0.0.1:8787`) with automated PII masking (`_mask_answer_if_pii`).
- **Data Hygiene**:
  - `answers.json`: **204** populated Q&A pairs, **0** blank keys, synced cleanly to `extension/answers.json`. Unmatched runtime prompts route to `logs/unknown_questions.json` (`476+` captured).

---

## 2. Automated Verification (`2026-12-08`)

- `.venv/bin/python -m compileall -q core/ scripts/ tests/`: **PASS (exit 0)**
- `.venv/bin/python -m unittest discover -s tests -v`: **PASS — 29/29 unit tests passed** (`test_core.py`, `test_mygreenhouse.py`, `test_web_showcase.py`, `test_wellfound_upgrade.py`)
- `cd web && npm run build`: **PASS (`vite v8.4.1`, `web/dist/` built cleanly)**
- `node --check extension/background.js extension/content.js extension/popup.js`: **PASS (exit 0)**

---

## 3. Cumulative Live Output & Platform Findings (`applications.csv`)

- **Cumulative Total Logged (`2026-12-06`–`2026-12-08`, `9,285` rows)**:
  - **2026-12-06**: `903` submitted (`ZipRecruiter=644`, `Wellfound=247`, `ATS=12`)
  - **2026-12-07**: `650` submitted (`ZipRecruiter=644`, `Wellfound=6`)
  - **2026-12-08**: **`270` submitted** (`ZipRecruiter=165` reaching `100/100` in `task-2994`, `MyGreenhouse=102` reaching `61` in `task-2994` before session cookie expiry halted cleanly on `needs_login`, `Wellfound=3`)
  - **Combined Submitted**: **`1,823` live AI applications** (`1,157` offsite ATS URLs queued in `queue/ats_overflow.jsonl`).
- **Confirmed External Platform Constraints**:
  - **Wellfound**: Enforces a hard server-side limit (`257` `Ongoing` items verified via `OngoingApplicationList`); once the ~3-minute `Scheduled/Undo` window closes, Wellfound exposes **no Withdraw/Archive control** and clears inactive applications naturally after **14 days**. `run_wellfound` checks live slots on startup and harvests up to `200` fresh offsite ATS links cleanly into `queue/ats_overflow.jsonl`.
  - **Lever**: Triggers interactive `hCaptcha` (`captcha_after_submit`) on submit; halts cleanly.
  - **Ashby**: Often returns `"There was a problem with the network connection."` anti-bot/rate-limit block on direct automated submits; detected cleanly.
  - **ZipRecruiter & MyGreenhouse**: Highest-yield live channels (`0` anti-bot bypasses).
