# MK Product Ecosystem — product boundaries (MK AutoApply)

MK AutoApply is **Product 01** of a two-product ecosystem. The other product is
**MK Gmail Handler** (https://github.com/mk-knight23/mk-gmail-handler). They are two
independent products with different responsibilities — not two modules of one
application. Each keeps its own repository, operational scripts, runtime state, tests,
documentation, configuration, logs, schedulers, dashboards, release versions and error
reporting.

| | **MK AutoApply** (this repo) | **MK Gmail Handler** |
|---|---|---|
| Stage | Before and during application | After application |
| Purpose | Find jobs, fill forms, submit applications, record submission evidence | Understand recruitment email, reply to recruiters, manage conversations, follow-ups, interviews |
| Owns | Discovery, portals, ATS, queues, form filling, screening-question resolution, resume selection/upload, submission, confirmation, dedupe, browser automation, worker orchestration, failure recovery, **the application ledger**, application-performance dashboard | Gmail monitoring, email retrieval/classification, recruiter conversation history and replies, email-based screening questions, resume attachments in email, follow-ups, interview scheduling, assessments, offers/rejections, notification + approval flow, communication analytics |
| Reads the other's data | — (owner of the ledger) | Application ledger is **read-only** for Gmail Handler |
| Must never build | Gmail integration, email classification, recruiter replies, email follow-ups, calendar/interview management, offer management, email analytics, profile generation, resume generation, job suitability scoring, subjective ranking | Job discovery, portal scraping, ATS application drivers, application submission/form filling, application workers/queues, scoring, resume-generation systems, profile builders, cold-email marketing |

## What MK AutoApply owns

- Job discovery and vacancy queues.
- Job-portal integrations (Wellfound, Indeed, ZipRecruiter, SimplyHired, HiringCafe,
  Google Jobs — permitted methods only).
- Employer ATS integrations (Greenhouse incl. MyGreenhouse, Lever, Ashby).
- Application form filling, screening question resolution, resume selection/upload.
- Application submission, confirmation and duplicate prevention.
- The **application ledger** (`applications.csv`) — company, role, application ID,
  platform, date, status and submission evidence — and the application-performance
  dashboard.
- Platform profile building/upgrading (profile-first gate).
- Browser automation, worker orchestration, technical-failure recovery.

**AutoApply's responsibility ends with submitting an application and recording its
actual submission status.** Email-based confirmation evidence belongs to Gmail Handler;
AutoApply may consume a separately approved evidence export in the future, but does not
monitor Gmail itself.

## Fixed platform scope

Only these nine platform ecosystems are authorized for development; do not expand
without explicit approval:

1. Wellfound
2. Indeed
3. ZipRecruiter
4. SimplyHired
5. HiringCafe
6. Google Jobs
7. Greenhouse (including MyGreenhouse)
8. Lever
9. Ashby

Use permitted discovery and application methods; respect platform restrictions (no
CAPTCHA/anti-bot bypass, no proxy rotation or fingerprint evasion, no unauthorized
submission methods, dry-run remains the default).

## Shared data rules

Both products may consume the existing **candidate profile** (`profile.json`),
**approved screening answer bank** (`answers.json`), **resume library** (`resumes/`) and
professional links. There is one approved source of truth for candidate information.
Neither product invents candidate facts or silently overwrites shared candidate data.

AutoApply (writable here): discovered vacancies, application queues, application
attempts, confirmed submissions, application identifiers, platform application evidence,
`applications.csv`.

Gmail Handler (not this repo): email messages, recruitment threads, email
classifications, application-to-email associations, outbound replies, follow-ups,
interview records, assessment records, recruitment outcomes, email-based confirmation
evidence.

## Integration and independence

- AutoApply exports/maintains the application records; Gmail Handler reads and
  synchronises them into its own database.
- No shared writable database. No unnecessary inter-service dependencies. No direct
  modification of the other repository.
- If Gmail Handler discovers information that could improve AutoApply's records, it
  exposes it through a separate evidence export — it never writes here.
- AutoApply keeps operating when Gmail Handler is unavailable, and vice versa.
  Starting, stopping, updating or restarting one product must not affect the other.
- Shared infrastructure (the persistent Chrome / `user_data/` profile, CDP `:9222`) is
  coordinated: never close another product's browser session or process.

## When a request crosses the boundary

If a requested feature belongs to the other product (e.g. Gmail monitoring, recruiter
replies, interview scheduling, email analytics), **document the requirement and stop —
do not implement it in this repository**. Do not start a third product without explicit
approval.

## Development philosophy

Simple, effective and working: fix bugs before features, improve existing
implementations before rewriting, reuse working components, avoid unnecessary
dependencies and complicated architectures, preserve historical data, measure real
improvements, respect privacy/authorization/platform rules, never fabricate candidate
information, and keep consequential decisions under human control.

## Success metrics for AutoApply

Measure application execution: confirmed applications, application throughput, form
completion rate, answer-bank coverage, platform reliability, technical-failure
reduction. (Communication metrics such as classification accuracy, reply quality and
interview coordination belong to Gmail Handler.)
