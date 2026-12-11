# Direct ATS & Multi-Board Expansion Playbook (`Ashby`, `Workable`, `Greenhouse`, `Lever`, `Dice`, `BuiltIn`)

## 1. Zero-Login Direct AI Startup Feeds (`scripts/scrape_ats_boards.py`)

High-growth AI companies host public, unauthenticated JSON job feeds that avoid login walls and Cloudflare blockers completely:

| ATS | Public JSON API | Form Driver | Key DOM Controls |
|---|---|---|---|
| **Ashby** | `https://api.ashbyhq.com/posting-api/job-board/{slug}` | `core/platforms/ats/ashby.py` | `input[name="_systemfield_name"]`, `input[name="_systemfield_email"]`, `input[type="file"]`, `button[type="submit"]` (`Submit Application`) |
| **Greenhouse** | `https://boards-api.greenhouse.io/v1/boards/{slug}/jobs` | `core/platforms/ats/greenhouse.py` | `#first_name` / `#last_name` / `#email` / React comboboxes / `#grnhse_iframe` (`?gh_jid=`), `#submit_app` or `button[type="submit"]` (`Submit application`) |
| **Lever** | `https://api.lever.co/v0/postings/{slug}?mode=json` | `core/platforms/ats/lever.py` | `input[name="name"]`, `input[name="email"]`, `input[name="org"]`, `#btn-submit` (`SUBMIT APPLICATION`) |
| **Workable** | Overflow URLs (`apply.workable.com/...`) | `core/platforms/ats/workable.py` | `input[name="firstname"]`, `input[name="lastname"]`, `input[name="email"]`, `input[name="headline"]`, `button[data-ui="apply-button"]` |

All four ATS drivers reuse `core/common/form_filler.py`:
- Visible-only anti-bot detection (`is_visible_captcha`) halts cleanly rather than bypassing Cloudflare/hCaptcha.
- Title-aware resume PDF selection (`resumes/{ai,client,support}/`).
- Unknown screening prompts log to `logs/unknown_questions.json` instead of polluting `answers.json` with empty keys.

---

## 2. Secondary Job Boards (`Dice` & `BuiltIn`)

- **Dice (`core/platforms/dice/driver.py`)**:
  - Searches `https://www.dice.com/jobs?q=<query>&filters.workplaceTypes=Remote&filters.easyApply=true`.
  - Cards link to `/job-detail/<uuid>`.
  - Clicking `Apply Now` opens `/job-applications/<uuid>/wizard` when logged in (or halts cleanly with `needs_login` if redirected to `/dashboard/login`).
- **BuiltIn (`core/platforms/builtin/driver.py`)**:
  - Searches `https://builtin.com/jobs/remote?search=<query>`.
  - Captures any exposed external ATS links (`greenhouse.io`, `lever.co`, `ashbyhq.com`, `workable.com`) straight into `queue/ats_overflow.jsonl`, or runs onsite application after one-time `setup_login.py --platform builtin`.

---

## 3. Commands

```bash
# Refresh direct public ATS AI queue (zero login needed)
.venv/bin/python scripts/scrape_ats_boards.py

# Refresh international remote boards + harvest ATS links
.venv/bin/python scripts/scrape_remote_boards.py

# Verify sessions across all platforms
.venv/bin/python scripts/verify_session.py --platform all

# Dry-runs
.venv/bin/python -u scripts/run.py --platform ats --max 5
.venv/bin/python -u scripts/run.py --platform dice --max 5
.venv/bin/python -u scripts/run.py --platform builtin --max 5

# Live ATS batch & detailed analytics
.venv/bin/python -u scripts/run.py --platform ats --send --target-sent 100
.venv/bin/python scripts/summary.py --detailed
```
