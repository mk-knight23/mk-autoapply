# Operations runbook

How to start, watch, stop and repair the engine. Written so that someone who has never
seen this project can run a batch without creating a duplicate application.

---

## 1. Before any batch

```bash
.venv/bin/python scripts/start_chrome.py                  # one persistent Chrome on :9222
.venv/bin/python scripts/ops/verify_session.py --platform all
.venv/bin/python scripts/ops/profile_setup.py --verify-only   # profile-first gate: every platform must be "ready"
.venv/bin/python scripts/ops/profile_setup.py --send          # populate any missing profile facts first
```

**Profile first.** `run.py` now gates every platform on its candidate profile before
applying (see `docs/PROFILE_FIRST.md`). A platform that reports `incomplete`,
`needs_login` or `unsupported` is skipped with a `[profile-gate]` line; fix it with
`profile_setup.py --send` or `scripts/setup/setup_login.py --platform <name>`, or bypass
deliberately with `--skip-profile-check`. `--profile-only` verifies/populates and exits
without applying.

`verify_session` prints one line per platform with `ALIVE=` and `BLOCKED=`. A platform with
`ALIVE=False` is signed out: run `scripts/setup/setup_login.py --platform <name>`, sign in by
hand in the Chrome window that opens, then re-verify. Never automate the login itself.

Do not start a batch while another batch is running on the same platform. Check first:

```bash
pgrep -af "scripts/run.py --platform"
```

---

## 2. Running a batch

Single platform, unattended:

```bash
.venv/bin/python -u scripts/run.py --platform ats --send --target-sent 50
```

Crash-resilient (recommended for anything long):

```bash
.venv/bin/python -u scripts/ops/supervise.py --platform ziprecruiter --target 100 --never-skip
```

`supervise.py` reads today's confirmed submissions from the ledger, runs the platform until that
target is met, restarts on crash with a 20 s pause, and gives up after `--max-attempts`
(default 15). Restarts are safe because the queue ledger marks submitted jobs and
`exclude_ambiguous.py` removes the jobs whose submit outcome was never confirmed.

Never launch a multi-platform run and single-platform runs at the same time, and never start
several runners from one shell `for` loop — they share a process group, so one death takes the
rest with it.

---

## 2a. The daily routine

```bash
.venv/bin/python scripts/ops/routine.py --status   # report only: submitted/target per platform
.venv/bin/python scripts/ops/routine.py            # top every ready platform up to 100 today
```

`routine.py` is the idempotent "top-up" launcher, safe to run from cron every couple of
hours. For each platform in `ats, ziprecruiter, mygreenhouse, indeed, wellfound, linkedin,
dice, builtin`:

- already at the day's target → `done`, untouched;
- a supervisor/runner already live for it → `running`, untouched (no duplicates);
- otherwise it runs `exclude_ambiguous.py`, ensures the persistent Chrome on :9222, then:
  - a platform with a recorded `ready` profile status in `logs/profile_status.json`
    launches straight away with `--skip-profile-check` — no browser profile pass;
  - a platform never checked before (a new platform) is verified/populated first and
    launched only if ready;
  - a platform with a recorded non-ready status (`needs_login`, `unsupported`, `unverified`)
    is reported from the cached status without touching the browser.

  The launch is a detached
  `supervise.py --platform <p> --target <remaining> --never-skip --skip-profile-check`
  (log: `logs/runs/routine-YYYYMMDD-<platform>.log`). Force a fresh profile pass for every
  platform with `routine.py --recheck-profiles`, or check one by hand with
  `profile_setup.py --platform <p> --send`.

`scripts/ops/routine_tick.sh` is the cron entry point (target from `MK_ROUTINE_TARGET`,
default 100). The Hermes cron job **MK AutoApply daily routine** runs it every 2 hours
between 07:00 and 23:00 IST and posts the report to the inbox. Its history is appended to
`logs/routine.log`.

---

## 2b. The answer-gap loop

```bash
.venv/bin/python scripts/ops/answer_loop.py --hours 3   # rank blocking questions against the resolver
```

`answer_loop.py` reads the ledger's unanswered/required-empty reasons for the last N hours
and sends every distinct question through `resolve_field_answer` with the live
`answers.json` / `profile.json`, splitting them into:

- **OPEN** — the resolver returns nothing: needs a truthful deterministic rule or a curated
  `answers.json` entry.
- **MISMATCH** — the resolver's value cannot satisfy the question's options (a number for a
  Yes/No radio): a resolver bug, like the old "Do you have 2+ years…?" → `3`.
- **COVERED** — already answerable; the skip came from a driver path that bypassed the
  shared resolver.

It writes `logs/answer_upgrade.md`. The loop: fix the top OPEN/MISMATCH entries in
`core/common/form_filler.py` (deterministic rules block / `_yes_no_repair`) or `answers.json`,
add a test, restart the affected platform runner, re-run the script — "recover, improve,
repeat". The Hermes cron job **MK AutoApply answer loop** runs the same cycle every 3 hours
while applying is live.

---

## 3. Watching

```bash
.venv/bin/python scripts/ops/summary.py            # today, per platform
.venv/bin/python scripts/ops/answer_gaps.py        # ranked unanswered questions -> logs/answer_gaps.md
tail -f logs/runs/<newest>.log                     # live progress
grep -o 'unanswered_required_question: [^)]*' <log> | sort | uniq -c | sort -rn | head
```

`answer_gaps.py` merges the ledger's `required_field_empty:` /
`unanswered_required_question:` reasons with `logs/unknown_questions.json` and tells you
which questions to add to `answers.json` once (the "OPEN — add to answers.json" rows) and
which are already answerable but were skipped by a driver path that bypassed the shared
resolver ("ANSWERED (bank)" rows).

Screenshots of confirmed submissions land in `logs/evidence/` with an `index.jsonl`
companion; `logs/eligibility_scan.jsonl` records the sponsorship/clearance verdict for
every ATS posting scanned. Set `MK_ELIGIBILITY_SKIP=1` to make ATS drivers skip postings
that explicitly refuse sponsorship or require citizenship/clearance.

The second-to-last command is the most useful tool in the project: the skip histogram tells you
which question phrasing to add next. Address the top entry before touching any selector.

---

## 4. Stopping, pausing, resuming

```bash
touch STOP                                  # every loop exits at its next check (not resumable)
touch PAUSE                                 # holds every runner at the next job boundary
rm PAUSE                                    # resume the same session where it stopped
pkill -f "scripts/run.py --platform"        # or kill a specific run
pkill -f "scripts/supervise.py"             # supervisors must be stopped too, or they restart the run
rm -f .ats_run.lock                         # only after confirming nothing is running
```

Three controls, in increasing severity:

| Control | Effect | Resume |
|---|---|---|
| `PAUSE` file | throttles every driver at its next job boundary (checked in `Throttle.wait`) and holds supervisors at the attempt boundary | `rm PAUSE` — same batch continues |
| `STOP` file | every loop exits at its next check | clear the file and relaunch |
| `pkill` | immediate, no cleanup | relaunch; queue state is on disk |

Order matters: stop the supervisors first, otherwise they restart the runner you just killed.

---

## 4a. Target roles (the simple filter)

`config.yaml` carries `target_roles` (twelve roles by default) and `excluded_roles`. A title
is in or out — there is no score:

- in when a role phrase or a synonym appears in the title, or the title carries an unambiguous
  AI token (`AI`, `ML`, `LLM`, `GenAI`, `machine learning`, `agentic`, …);
- out otherwise. "Python Developer", "Full Stack Developer" and "Software Engineer" only match
  when they also carry an AI signal.

Word boundaries stop "Email Marketing" matching `AI` and "HTML" matching `ML`. Discovery
(Indeed GraphQL, Glassdoor, SimplyHired) filters on this gate; `discover_indeed.py
--all-roles` bypasses it when you want the raw pool.

---

## 5. After every batch

```bash
.venv/bin/python scripts/ops/exclude_ambiguous.py --dry   # review
.venv/bin/python scripts/ops/exclude_ambiguous.py         # apply
```

This marks jobs whose submit outcome was ambiguous (`captcha_after_submit`,
`ashby_no_confirmation`, `*_after_submit`) as completed, so no future run re-applies to them.
Skipping this step is how duplicate applications happen.

### One application per company (standing rule)

`core/common/company_guard.py` enforces the user's rule: **one company = one application,
one job, one URL — never apply to the same company twice.** When a company already has an
application in `applications.csv` (`submitted`, `submission_unknown`, `needs_review`, or an
ambiguous submit outcome that probably landed) it is permanently closed: every other role,
URL or platform at that company is skipped with reason `company_already_applied`. Company
identity matches on any of: normalised name (case, punctuation, parentheticals, legal
suffixes Inc/LLC/Ltd/Corp/PBC), company root domain from the URL or `company_domain`
(`careers.stripe.com` → `dom:stripe.com`), and the ATS slug in the application URL
(`boards.greenhouse.io/stripe/...`, `jobs.lever.co/stripe/...`,
`jobs.ashbyhq.com/stripe/...`, `apply.workable.com/stripe/...` → `name:stripe`).
Requisition-level checks (platform job id, canonical URL, ATS requisition id,
company+normalised title → `requisition_already_applied`) still apply on top. Claims are
per company (`logs/company_claims/<company>.json`), so two runners can never open two roles
at the same company concurrently. The set is memoised and refreshes as soon as the ledger
changes.

**One attempt per company too (2026-12-18).** A company is burned the first time its
application page/form is actually opened — including attempts that `failed` (e.g. Stripe
`form_not_ready` repeated 200+ times with zero submissions) or `skipped` at the form
(unanswered required question, validation error, no submit button, modal incomplete,
captcha, cover-letter-only). Those companies are skipped with reason
`company_already_attempted` on every platform, exactly like applied ones ("never open the
same website twice"). Browser/tab infrastructure faults (Chrome closed, execution context
destroyed) do **not** burn a company, and discovery-level skips (`unavailable_offsite_ats`,
`red_qualification_blocker`, `portal_no_apply_control`, dry runs) do not either. A portal
saying `already_applied` counts as an application.

Then check for duplicates directly:

```bash
awk -F, '$1 ~ /^2026-12-11T/ && $0 ~ /,submitted,/ {print $2"|"$3}' applications.csv \
  | sort | uniq -d
```

Expect zero. One known historical duplicate (Anthropic, 2026-12-10) is permanent.

---

## 6. When a platform "is not working"

Diagnose in this order, and only then touch code:

1. **Session** — `verify_session`. Signed out looks exactly like a broken driver.
2. **Quota** — Wellfound refuses every new application at ~257 active. The log says
   `Active Ongoing applications on account: 272`. That is a platform cap, not a bug.
3. **Skip histogram** — if one question family dominates, the answer bank is missing a phrasing.
4. **One-form inspection** — `scripts/tools/ats_doctor.py <job-url>` opens the form, runs the real
   filler and prints every field with its resolved answer plus what would block submission.

---

## 7. Escalation rules

- **CAPTCHA or challenge** → stop that platform, tell the user. Never solve, bypass or outsource
  it.
- **Honeypot** (e.g. *solve for X: 1 + X = 3*, "if you are an AI select the word…") → skip and
  record. Answering marks the account as a bot.
- **A question asking for a fact we do not hold** (clearance, degree, salary history,
  self-identification) → never invent. `never-skip` fills "N/A" for free text only.
- **A duplicate discovered after the fact** → record it, do not hide it. The ledger's value is
  that it is true.

---

## 8. Useful tools

| Tool | Use |
|---|---|
| `scripts/ops/supervise.py` | Restart-until-target runner |
| `scripts/ops/exclude_ambiguous.py` | Remove unconfirmed submits from future runs |
| `scripts/ops/summary.py` | Daily per-platform totals and top skip reasons |
| `scripts/ops/verify_session.py` | Login/blocked state per platform |
| `scripts/tools/ats_doctor.py` | Inspect one application form without submitting |
| `scripts/tools/inspect_smartapply.py` | Dump an Indeed SmartApply step; `--try` fills and clicks |
| `scripts/tools/indeed_assist.py` | Co-pilot: fills each Indeed step as a human advances it |
