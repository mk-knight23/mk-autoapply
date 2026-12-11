# QA Report — MK Auto Apply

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
