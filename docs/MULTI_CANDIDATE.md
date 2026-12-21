# Multi-Candidate Architecture & Private Operations (`v1.0.26+`)

MK AutoApply supports isolated multi-candidate workspaces alongside the primary owner workflow (`MK-0001`).

## Core Principles

1. **Permanent Candidate IDs (`MK-XXXX`):** `MK-0001` is reserved for the existing repository owner. Additional candidates receive sequential validated IDs (`MK-0002`, `MK-0003`, ...).
2. **Candidate paths (`CandidateContext`):** Candidate workspaces reside inside `$MK_DATA_DIR/candidates/<ID>/` (default: `../mk-autoapply-data`, outside the git repository). These paths are intended to separate profiles, answers, resumes, queues and evidence; complete isolation, especially across browser sessions, has not been independently established.
3. **Zero Owner Fallback:** Missing candidate facts (country, state, work authorization, salary, demographics, resume path, cover-letter identity) return `None` / empty cleanly rather than falling back to the owner's personal defaults.
4. **Dry-Run Safety Gate:** Non-owner candidates (`MK-0002+`) are restricted to dry-run / preparation mode even when marked approved. Live execution remains blocked until identity, browser ownership, scope, resume, limits and evidence controls are independently verified. A global or candidate `STOP` prevents starting a run.

This implementation is not ready for a multi-candidate pilot: browser ownership, hard submission limits, migration rollback and complete end-to-end isolation remain unverified. Do not run a production migration based on the current rollback implementation.
5. **Reversible Owner Migration:** `migrate_owner_to_mk0001()` creates a timestamped pre-migration backup, preserves all repository-root originals untouched, verifies exact CSV row counts and file parity, writes `migration_manifest.json`, and supports clean rollback via `rollback_owner_migration()`.

## Directory Layout

```
../mk-autoapply-data/                 (or $MK_DATA_DIR)
  registry.sqlite                     SQLite candidate registry & shared_jobs cache
  backups/                            Timestamped pre-migration & export archives
  shared/                             Public discovered jobs & shared templates (no PII)
  candidates/
    MK-0001/
      profile.json
      preferences.json
      answers.json
      authorization.json
      applications.csv
      queue_state.json
      resumes/
      cover_letters/
      browser_data/
      queues/
      logs/company_claims/
      logs/evidence/
      reports/
```

## CLI Usage

```bash
# List managed candidates
.venv/bin/python scripts/ops/candidates.py list

# Onboard a new candidate (restricted to dry-run by default)
.venv/bin/python scripts/ops/candidates.py create \
  --name "Elena Rostova" --email elena@example.com \
  --country "United States" --city Austin --years 6 \
  --roles "Backend Engineer,Platform Engineer"

# Attach a resume PDF/DOCX cleanly
.venv/bin/python scripts/ops/candidates.py upload-resume MK-0002 /path/to/resume.pdf

# Check factual readiness & run isolated dry-run
.venv/bin/python scripts/ops/candidates.py readiness MK-0002
.venv/bin/python scripts/run.py --candidate MK-0002 --platform ats --limit 3

# Pause / Resume / Stop / Export
.venv/bin/python scripts/ops/candidates.py pause MK-0002
.venv/bin/python scripts/ops/candidates.py resume MK-0002
.venv/bin/python scripts/ops/candidates.py stop MK-0002
.venv/bin/python scripts/ops/candidates.py export MK-0002

# Reversible owner migration & rollback
.venv/bin/python scripts/ops/candidates.py migrate-owner
.venv/bin/python scripts/ops/candidates.py rollback-migration /path/to/migration_manifest.json
```

## Private Operations Console & Authentication

Start locally on `127.0.0.1` with a private admin token:

```bash
export MK_ADMIN_TOKEN="$(.venv/bin/python scripts/web/web_server.py --generate-token)"
.venv/bin/python scripts/web/web_server.py --port 8787
```

Open `http://127.0.0.1:8787/dashboard` (redirects to `/login`, issues an opaque `HttpOnly; SameSite=Strict` session cookie with 8h expiration). Sessions are process-local and are invalidated on logout or server restart. Private admin routes fail closed (`401`/`503`) if `MK_ADMIN_TOKEN` is unconfigured. The current public snapshot contains aggregate metrics only; previously published versions and Git history require separate privacy review.

Live schedules fail closed when submitted ledger timestamps lack a UTC offset. New application records include an offset, but existing logs may contain ambiguous timestamps; scheduled live execution is therefore not operationally ready. Dry runs remain available.

### Scheduling & Resume Parsing

```bash
# Preview owner migration counts safely without mutating files
.venv/bin/python scripts/ops/candidates.py preview-migration

# Extract PDF / DOCX onboarding facts (untrusted text sanitized cleanly)
.venv/bin/python scripts/ops/candidates.py parse-resume /path/to/resume.docx

# Configure & execute fair multi-candidate sequential scheduling
.venv/bin/python scripts/ops/candidates.py schedule-set MK-0002 --platforms ats --timezone America/Toronto --start-hour 9 --end-hour 18 --daily-limit 15 --mode dry_run
.venv/bin/python scripts/ops/routine.py --multi-candidate

# Shared public discovery catalog & deterministic candidate distribution (v1.0.28)
.venv/bin/python scripts/ops/candidates.py shared-ingest public_jobs.json
.venv/bin/python scripts/ops/candidates.py shared-distribute
```
