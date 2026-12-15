# Roadmap — MK AutoApply

Scope is fixed: **one product, nine platform ecosystems, maximum legitimate confirmed
applications**. Post-application recruitment email is owned by MK Gmail Handler and is
never on this roadmap (`docs/PRODUCT_BOUNDARIES.md`).

Current release: **v1.0.0 — Synchronized Product Baseline** (2026-12-15).

## Shipped through v1.0.0

- Persistent-Chrome CDP engine, dry-run default, assisted mode, STOP/PAUSE, atomic ATS lock.
- Drivers for Wellfound, ZipRecruiter, Indeed, MyGreenhouse, Greenhouse, Lever, Ashby
  (plus SimplyHired/HiringCafe discovery and legacy adapters kept out of the primary
  campaign).
- Shared form filler: text, textarea, select, react-select keyboard pick, radios,
  checkboxes, uploads, iframes, wizards, required-field and expired-posting detection.
- Screening answer engine: curated bank + fuzzy match + intent rules, unknown-question
  capture, answer-gap proposals, truthful eligibility rules derived from `profile.json`.
- Retry gating (never retry ambiguous submissions or expired postings).
- **Profile-first gate with continuous upgrade** (`core/profile/`, `profile_status.json`,
  `profile_setup.py`).
- Confirmation-only application ledger and public telemetry showcase with PII masking.
- Synchronized v1.0.0 standardization: docs set (boundaries, architecture, operations,
  release process, roadmap), AGENTS/CLAUDE guidance, CI workflow, version sync tooling,
  SEO/structured-data website.

## Near-term priorities (v1.0.1 → v1.0.x)

Each item ships only with tests and a tested release (`+0.0.1`).

1. **ZipRecruiter modal screening questions** — reproduce the unanswered combobox-button
   question class from `logs/zr_modal_dump.json` and resolve it in the shared filler.
2. **Ashby validation failures** — root-cause `ashby_validation: Your form needs
   corrections` (Sierra, Ramp) and the stuck degree-classification textarea.
3. **Profile adapters for the remaining account platforms** — confirm BuiltIn's profile
   URL; sign-in flow for Dice/LinkedIn; structured-section editing for ZipRecruiter work
   experience/education/skills and Wellfound react-select pickers.
4. **Answer-bank coverage** — mine `logs/unknown_questions.json`, group equivalent
   phrasings, propose reviewed answers (`scripts/ops/answer_gaps.py`), keep legal
   attestations human-controlled.
5. **Discovery unification** — one coordinator over the nine ecosystems: normalized job
   records, ATS destination detection, canonical dedupe, expired-vacancy filtering,
   checkpoints and transient-failure recovery. HiringCafe structured discovery; Google
   Jobs stays manual-import only.
6. **Deduplication hardening** — evaluate SQLite as a transactional store for claims and
   state while keeping `applications.csv` history intact; canonical employer URL /
   requisition-ID dedupe.
7. **Worker orchestration & supervision** — per-platform worker isolation, heartbeats,
   vacancy claims, pause/resume, bounded recovery; only replace `.ats_run.lock` after
   concurrency safety is proven.
8. **Dashboard** — operational controls (start/pause/resume/stop/dry-run/assisted),
   worker health, confirmation-pending queue, unknown-question and answer-coverage views —
   inside the existing React website, private controls kept separate from the public page.
9. **Confirmation evidence** — reconcile local evidence (confirmation text, application
   IDs, applicant history) into a confirmation-pending queue; never retry ambiguous runs.

## Explicitly out of scope

Gmail integration, email classification, recruiter replies, follow-ups, interview or
offer management, email analytics, profile/resume generators, job suitability scoring or
ranked recommendations, multi-user SaaS, new platforms beyond the nine without approval.
