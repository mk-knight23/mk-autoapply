# Setup, Configuration & Troubleshooting

Everything here is candidate-agnostic. No personal data ships in this repository — you
provide your own profile, answers and resumes.

---

## 1. Environment & a single persistent Chrome

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
playwright install chromium
.venv/bin/python -m unittest discover -s tests -v
```

Then launch or attach to **one persistent headed Chrome** (`127.0.0.1:9222`,
`--user-data-dir=./user_data`):

```bash
.venv/bin/python scripts/start_chrome.py
```

- Managed in `core/common/browser.py` with `keep_open=True` and `--use-mock-keychain`
  (macOS) so Playwright-created cookies and tabs survive across commands.
- `headless=True` is prohibited: DataDome and Cloudflare challenge headless Chromium
  immediately. A single visible window is also what lets you clear a CAPTCHA by hand.

---

## 2. Profile, resumes & answer bank

Create your own from the examples — these files are gitignored:

```bash
cp profile.example.json  profile.json
cp answers.example.json  answers.json
mkdir -p resumes
```

- **`profile.json`** — identity, contact links, work history, education, active
  `resumePath` and `resumeVariants`. Every driver reads it; nothing is hard-coded.
- **`resumes/`** — one PDF per track (e.g. `resumes/ai/`, `resumes/client/`,
  `resumes/support/`). The engine picks a variant by job title; `resumePath` is the default.
- **`answers.json`** — a flat `{question: answer}` map. Unrecognised prompts during a run
  are appended to `logs/unknown_questions.json` so the bank stays blank-free.
- **`core/common/answers.py`** matches in three tiers: **normalized exact → fuzzy
  (difflib > 0.85) → semantic intent rules**. Intent rules only fire when their canonical
  key exists in the bank, so keep the canonical entries.

---

## 3. Showcase website (`web/`)

```bash
python scripts/web/build_web_data.py     # regenerate snapshot.json from live telemetry
cd web && npm install && npm run build   # production bundle into web/dist
cd .. && python scripts/web/web_server.py --port 8787
```

The server exposes `/api/overview`, `/api/applications` and `/api/health` alongside the
static bundle, so the site can show a live CSV view or a frozen snapshot.

---

## 4. `config.yaml` reference

### `throttle`
- `min_delay_sec` / `jitter_pct` — delay and ± randomisation between actions.
- `max_per_day` — daily submission cap, counted from `applications.csv`.

### `wellfound`
- `search.roles`, `search.locations`, `search.max_pages` — search grid scraped by
  `scripts/scrape/scrape_wellfound.py` into `queue/wellfound.jsonl`.
- `title_must_contain` — restrict to AI/ML/LLM/NLP/GenAI/Agent titles.
- `cover_letter: rotate` — picks among the templates in `core/common/cover_letters.py`.
- `use_external_client` — optional TLS-impersonation client (`curl_cffi`).

### `ziprecruiter`
- `queries` — ordered AI searches.
- `location` / `remote_only` — normalises "Remote" to a country + remote filter.
- `quick_apply_only` — skip cards without a Quick apply badge.

### `mygreenhouse`
- `base_url`, `work_type`, `queries`, `max_pages` — native applications inside
  `my.greenhouse.io` once signed in.

### `indeed`, `dice`, `builtin`
- `indeed` — SmartApply searches, `easily_apply_only`, `fromage`, ATS overflow capture.
- `dice` — remote easy-apply queries routing into the application wizard after sign-in.
- `builtin` — remote AI queries capturing external ATS destinations.

### `ats` / `ats_boards`
- Public, unauthenticated company slugs across Greenhouse, Lever and Ashby, scraped by
  `scripts/scrape/scrape_ats_boards.py` into `queue/ats_overflow.jsonl`.
- Bad slugs cost one warning line each, so breadth is cheap — add companies freely.

### `extension`
- Open `chrome://extensions` → Developer mode → Load unpacked → select `extension/`.

---

## 5. Environment Variables & Runtime Flags

All runtime environment variables are optional and default to safe, dry-run/local behavior:

| Variable | Required | Default | Expected Format | Failure / Behavior |
|---|---|---|---|---|
| `MK_CDP_PORT` | Optional | `9222` | Integer (`1–65535`) | Overrides local Chrome DevTools Protocol port (`--port` CLI flag takes precedence, then `MK_CDP_PORT`, then `PORT`, then `9222`). |
| `PORT` | Optional | `8787` (web) / `9222` (CDP fallback) | Integer (`1–65535`) | Sets default web server port in `scripts/web/web_server.py` and secondary CDP fallback. |
| `MK_SUPPRESSED_LOG` | Optional | `"logs/suppressed.jsonl"` | Filesystem path | Redirects structured suppressed-exception diagnostic log (`scripts/ops/suppressed_report.py`). |
| `MK_ELIGIBILITY_SKIP` | Optional | Unset (`0`) | `"1"` to enable | When `"1"`, ATS drivers skip postings whose text indicates no sponsorship or citizenship/clearance requirements. Otherwise report-only to `logs/eligibility_scan.jsonl`. |
| `MK_EVIDENCE` | Optional | `"1"` | `"0"` to disable | Captures confirmation screenshots and index rows into `logs/evidence/`. Best-effort; never crashes a run on disk errors. |
| `MK_EVIDENCE_DIR` | Optional | `"logs/evidence"` | Filesystem path | Redirects confirmation screenshot output directory. Created automatically if missing. |
| `MK_NEVER_SKIP` | Optional | Unset (`0`) | `"1"` to enable | Fills required free-text inputs with `"N/A"` when no answer exists (never applies to yes/no, clearance, degree, salary, or self-ID). |
| `MK_DEBUG_FILL` | Optional | Unset | Non-empty (`"1"`) | Emits verbose field/combobox fill diagnostics via logger debug output. |
| `MK_BROWSER_TESTS` | Optional | Unset (`0`) | `"1"` to enable | Enables opt-in Chromium integration tests (`tests/test_greenhouse_browser.py`, `tests/test_browser_integration.py`). |
| `MK_TEST_CHROMIUM` | Optional | Unset (Playwright default) | Path to Chromium binary | Overrides Chromium executable path for local/CI browser tests. |
| `VITE_BASE` | Optional | `"/"` | URL base path (e.g. `"/mk-autoapply/"`) | Sets Vite asset base path during `npm run build` for GitHub Pages deployment. |

Local Chrome DevTools Protocol runs on `127.0.0.1:9222` by default and is configurable via `scripts/start_chrome.py --port <PORT>` (never expose this port publicly).

### QA, Lint & Benchmark Commands

```bash
.venv/bin/python -m unittest discover -s tests
MK_BROWSER_TESTS=1 .venv/bin/python -m unittest tests/test_greenhouse_browser.py tests/test_browser_integration.py -v
.venv/bin/ruff check core scripts tests --select F401,F841,E401,E702,E741
.venv/bin/mypy core scripts --ignore-missing-imports --explicit-package-bases
.venv/bin/python scripts/ops/benchmark.py
.venv/bin/python scripts/ops/summary.py --metrics
(cd web && npm run lint && VITE_BASE=/mk-autoapply/ npm run build)
```

---

## 6. Troubleshooting

| Issue | Resolution |
|---|---|
| `blocked_cloudflare`, DataDome, CAPTCHA | The runner halts and never bypasses a challenge. Solve it manually in Chrome, `rm STOP`, resume. |
| `needs_login` | Run `scripts/setup/setup_login.py --platform <name>` and sign in manually once. |
| `daily cap reached` immediately | Raise `max_per_day` in `config.yaml` only if intentional. |
| New unanswered prompt | It is logged to `logs/unknown_questions.json`; add it to `answers.json` and resume. |
| Emergency halt | `touch STOP` in the project root; clear with `rm STOP`. |
| `page.goto` failures | Transient; `goto_with_retry` retries three times with backoff before failing. |
| Locked out of a platform | That is a rate limit, not a bug. Stop, wait, lower the daily cap. |
