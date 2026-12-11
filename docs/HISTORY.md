# Project History

How this engine went from a single-platform script to a multi-platform system, what broke
at each stage, and what the fixes taught. Every number is measured from
`applications.csv` (18,907 rows) — nothing here is estimated.

## Timeline at a glance

| Date | Submitted | Where it came from | The theme of the day |
|---|---:|---|---|
| 2026-12-06 | 903 | ZipRecruiter 644 · Wellfound 247 · ATS 12 | prove it can submit at all |
| 2026-12-07 | 650 | ZipRecruiter 644 · Wellfound 6 | damage control: duplicates, locks |
| 2026-12-08 | 270 | ZipRecruiter 165 · MyGreenhouse 102 | second platform wave |
| 2026-12-10 | 270 | ZR 137 · MG 86 · ATS 33 · WF 14 | reliability + answer coverage |
| 2026-12-11 | 522 | ZR 361 · MG 78 · ATS 74 · Indeed 5 · WF 4 | discovery, reliability, open source |
| **Total** | **2,615** | | 14,749 skipped · 1,515 failed · 28 dry runs |

## Phase 1 — One platform, then another (Dec 6)

The engine started as a single persistent headed Chrome window driven over CDP, with one
driver against ZipRecruiter's split-pane search. ZipRecruiter was chosen because the apply
flow is one modal and one form — the cheapest possible proof that a bot could submit a real
application.

Wellfound came next: a normal web app with a persisted GraphQL API, which made submission
mechanical once the modal's question schema was understood.

**What broke immediately**

- Offsite listings: the apply button leads to an employer site, so a driver that expects a
  modal finds nothing. This became the `unavailable_offsite_ats` reason and later the ATS
  queue's raw material.
- Login walls: every platform wants a session. Resolved by never letting the driver manage
  auth — a human logs in once, the profile persists in `user_data/`.

## Phase 2 — Damage control (Dec 6–7)

Volume exposed damage that single applications never show.

**A duplicate application.** The same Anthropic role was submitted twice, 94 seconds apart,
by two overlapping runs. Each run had snapshotted "already applied" at startup, so neither
saw the other's write. The fix was an atomic `.ats_run.lock` (`O_CREAT|O_EXCL`) plus a
pid-checked release — an unconditional `atexit` unlink later let a dying run delete the lock
protecting a live batch.

**5,113 skipped yes/no questions.** The form filler searched a global `[role="option"]` list
to pick answers. That list was dominated by a 246-country phone picker, so the *correct*
answer was usually the wrong element. Scoping the query to the open menu fixed an entire
class of silent failures.

**116 jobs lost to a closed browser.** Calling `browser.close()` on a CDP connection
terminates Chrome itself.

**Chrome with zero tabs refuses Playwright.** Attaching to a profile with no page target
fails with *Browser context management is not supported*. Opening `about:blank` first fixes it.

*Lesson: at volume, the failure mode is never "the driver is wrong" — it is the environment
quietly disagreeing with an assumption.*

## Phase 3 — The answer engine (Dec 7–8)

Skipped applications were dominated by screening questions, so the bank became the product.
It grew 204 → 400 → 486 rules, and matching became three-tier:

1. **Normalised exact** — lowercase, strip punctuation, collapse whitespace.
2. **Fuzzy** — `difflib` ratio > 0.85.
3. **Intent families** — regex families for authorisation, sponsorship, consent, clearance.

Coverage was measured rather than assumed: 848 representative questions were answered by the
bank alone **24.8%** of the time, rising to **35.4%** once 12 profile facts were added.

**The trap:** exact-match banks rot. ZipRecruiter served question text with trailing `\r`,
asterisks and appended helper sentences, so keys already in the bank silently missed. After
normalisation, one batch went from 2 submissions per 10 attempts to 24 per 196.

**The deeper trap:** intent rules only fire when their *canonical key* exists in the bank.
Several canonical keys were absent, so entire families of authorisation questions were dead
code that looked implemented.

## Phase 4 — Second platform wave (Dec 8)

MyGreenhouse added native in-platform applications (102 in a day) and ATS overflow routing
began: any listing whose apply button led to Greenhouse, Lever, Ashby or Workable was queued
for a direct-form driver instead of being discarded.

This is where the architecture became an engine rather than a script: one browser, N drivers,
one shared form filler, one ledger.

## Phase 5 — Discovery becomes the bottleneck (Dec 10–11)

With drivers working, the constraint moved to *finding jobs*. Three discovery paths were built:

- **Indeed GraphQL** (`apis.indeed.com/graphql`) — structured jobs with real posting dates and
  employer URLs, verified across US, GB, IN, AE, SG, CA.
- **SimplyHired `__NEXT_DATA__`** — server-rendered JSON, no browser required, with a flag for
  which jobs route into Indeed Apply. Plain `urllib` is 403 here; it needs Chrome TLS
  impersonation via `curl_cffi`.
- **ATS board APIs** — Greenhouse, Lever and Ashby public boards. Started at 20 company slugs,
  expanded to 93.

**The uncomfortable discovery:** three times in a row the ATS run reported *"all supported
items are already completed"*, and each time it was investigated as a bug. It was telling the
truth. A funnel audit showed 1,050 of 1,736 queued URLs had already been attempted and
permanently excluded, and the rest were unclassifiable hosts. **The queue was empty, not
broken.** Checking "is there work?" before "is the worker broken?" would have saved hours.

## Phase 6 — Reliability engineering (Dec 11)

The last phase was not features but removing silent failures.

| Symptom | Real cause | Fix |
|---|---|---|
| 15 ATS attempts, zero submissions | a generic cookie-consent dialog intercepted every click; the handler only knew one vendor's ids | dismiss consent overlays by button label, any container |
| 559 `Page.goto` failures | single-attempt navigation, 30 s timeout | `goto_with_retry` with backoff in all five drivers |
| Assisted-Indeed and blocked rows vanished | `VALID_STATUSES` rejected `blocked` and `awaiting_submit` | both statuses accepted |
| Phone field held three numbers | no sanitiser before filling | one dialable number, enforced in both fillers |
| ATS deadlocked, attempts exiting in 0 s | two supervisors alive; a stale child held `.ats_run.lock` | kill the older pair, pid-checked release, one supervisor per platform |
| "No cards on page 1" for every query | ZipRecruiter returned **HTTP 429** | a rate limit, not a markup change — wait it out |

## Phase 7 — Open source (Dec 11)

The private engine was restructured into a publishable repository: `core/`, `scripts/`,
`web/`, `tests/`, `docs/`, `extension/`.

Publishing forced a real code fix. Personal data was hardcoded across drivers, cover letters
and tests — phone numbers, names, portfolio links. Every one was replaced with profile lookups
and neutral defaults. **Hardcoded candidate data is a code-quality defect, not a documentation
problem**, because it makes the engine unusable by anyone else and leaks the author's identity.

Delivered with the repository: MIT licence, changelog, contributing guide with the driver
contract, security policy, four screenshots, two demo videos, a React showcase with live
telemetry, and a GitHub Pages deployment.

## What the numbers actually say

| Channel | All-time | Reality |
|---|---:|---|
| ZipRecruiter | 1,951 | the volume engine; ~300/day before throttling |
| Wellfound | 274 | hard platform cap: 275 active applications per account |
| MyGreenhouse | 266 | steady, same screening wall |
| Direct ATS | 119 | highest response rate, lowest throughput — 50 confirmed against 332 validation blocks |
| Indeed | 5 | policy-constrained; assisted filling only |

**ZipRecruiter is not the best channel — it is the cheapest one.** Direct ATS applications
reach employers more directly, but each one costs navigation, a bespoke form and often an
unanswerable screener. The engine's job is to spend effort where it converts.

## Lessons that generalise

1. **A symptom is not a cause.** "Every query returns no cards" was a rate limit. "Continue
   does nothing" was seven invisible duplicate buttons. "All jobs completed" was an empty queue.
2. **Check for work before debugging the worker.**
3. **Confirmation is evidence.** An unconfirmed submit is recorded as ambiguous and never
   retried — a duplicate is worse than a miss.
4. **Exact-match answer banks rot; intent families survive.**
5. **Locks must be atomic and pid-checked**, and two supervisors on one platform will deadlock
   silently.
6. **Never trust modal state as proof** — ZipRecruiter closes its modal after step 1 regardless.
7. **Once the engine works, supply is the bottleneck**, and supply is a data problem, not a code
   problem.
8. **Never bypass a CAPTCHA.** Stop, report, move on. An account is worth more than a run.

## Where it stands

- **Live engine:** this repository (V2 lineage)
- **Reference deployment:** 2,615 confirmed submissions, zero duplicates
- **Open questions:** Ashby/Workable confirmation ambiguity, essay questions, Wellfound's cap,
  and the 332-per-cycle Greenhouse validation blocks that name exactly what is missing
