# AGENTS.md — working in MK AutoApply

Guidance for coding agents (and humans) working in this repository.

## What this product is

**MK AutoApply** — open-source, self-hosted AI-powered job application automation engine.
It discovers jobs, fills real application forms in your own logged-in Chrome (CDP), resolves
screening questions from an approved answer bank, submits, and records confirmation evidence.

**Current version:** authoritative source is the repo-root [`VERSION`](VERSION) file.
Read it with `core.version.get_version()` — never hardcode the version elsewhere.

**Scope (fixed):** exactly nine platform ecosystems — Wellfound, Indeed, ZipRecruiter,
SimplyHired, HiringCafe, Google Jobs, Greenhouse (incl. MyGreenhouse), Lever, Ashby.
Do not add platforms without owner approval.

## Hard boundaries

- Product boundaries are defined in [`docs/PRODUCT_BOUNDARIES.md`](docs/PRODUCT_BOUNDARIES.md).
  This repo is Product 01 only. **Do not build** Gmail integration, email classification,
  recruiter replies, follow-ups, calendar/interview scheduling, email analytics, profile
  generators, resume generators, job scoring or candidate ranking. If a request belongs to
  MK Gmail Handler, document it and stop.
- Never add CAPTCHA/anti-bot bypass, proxy rotation, fingerprint evasion, or account-limit
  workarounds. Dry-run is the default; `--send` is the only way to submit.
- Never fabricate candidate facts. Legal attestations, work authorization, sponsorship and
  consent answers must be truthful and derived from `profile.json` / `answers.json`.
- Never commit private data: `profile.json`, `answers.json`, `applications.csv`, `resumes/`,
  `user_data/`, `logs/`, `config.yaml`, `queue_state.json`, `.env*`.
- Never call `browser.close()` from a driver; never restart the shared Chrome because one
  tab failed.
- Profile-first: every platform must have a verified complete profile before applying
  (`core/profile/`, `scripts/ops/profile_setup.py`, `scripts/run.py` gate).

## Layout

```
core/common/      browser (CDP), form_filler, answers, guards, cover_letters, resumes,
                  eligibility, evidence, queue_state, throttle, logger, target_roles
core/platforms/   portal drivers: wellfound, ziprecruiter, indeed, simplyhired, hiringcafe,
                  mygreenhouse, dice, builtin, linkedin (legacy), ats/ (greenhouse, lever,
                  ashby, workable, overflow), aggregator, ats_secondary
core/profile/     canonical profile payload, per-platform profile adapters, gate
core/version.py   authoritative version reader (VERSION file)
scripts/run.py    main orchestrator (CLI, workers, retry policy, profile gate, STOP/PAUSE)
scripts/ops/      profile_setup, verify_session, summary, answer_gaps, supervise, version_sync
scripts/setup/    one-time login/profile helpers
scripts/scrape/   discovery scripts
scripts/web/      build_web_data.py — aggregate ledger → website snapshot
web/              React + Vite showcase website (gold/sky-blue telemetry console)
tests/            unittest regression suite
docs/             runbooks, playbooks, specs, boundaries, architecture, release process
```

## Commands

```bash
# Tests (must pass before any release)
.venv/bin/python -m unittest discover -s tests

# Version parity check (CI runs this)
.venv/bin/python scripts/ops/version_sync.py --check

# Profile-first verification / upgrade
.venv/bin/python scripts/ops/profile_setup.py --verify-only
.venv/bin/python scripts/ops/profile_setup.py --send

# Dry-run then live (dry-run is default)
.venv/bin/python scripts/run.py --platform ats --limit 3
.venv/bin/python scripts/run.py --platform ats --limit 3 --send

# Website snapshot + build
.venv/bin/python scripts/web/build_web_data.py
cd web && VITE_BASE=/mk-autoapply/ npm run build

# CLI version
.venv/bin/python scripts/run.py --version
```

## Definition of done

1. Tests pass (`unittest discover -s tests`).
2. `scripts/ops/version_sync.py --check` passes after a release bump.
3. Website builds (`npm run build`) and snapshot excludes private data.
4. Docs (`README.md`, `CHANGELOG.md`, relevant `docs/*.md`) updated to match behaviour.
5. No new secrets or private files staged.
6. Product boundaries respected (no out-of-scope features).

## Release discipline

Patch version increments by exactly `0.0.1` per completed, tested release
(`1.0.0 → 1.0.1 → …`). Full checklist: [`docs/RELEASE_PROCESS.md`](docs/RELEASE_PROCESS.md).
Use `scripts/ops/version_sync.py --bump` — it is the only sanctioned way to change VERSION.
Both MK products (AutoApply and MK Gmail Handler) share the release numbering series; the
owner coordinates official numbers — do not touch the other repository.
