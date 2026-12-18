# Multi-Candidate Architecture & Private Operations (`v1.0.26+`)

MK AutoApply supports isolated multi-candidate workspaces alongside the primary owner workflow (`MK-0001`).

## Core Principles

1. **Permanent Candidate IDs (`MK-XXXX`):** `MK-0001` is reserved for the existing repository owner. Additional candidates receive sequential validated IDs (`MK-0002`, `MK-0003`, ...).
2. **Strict Isolation (`CandidateContext`):** Every candidate resolves isolated paths inside `$MK_DATA_DIR/candidates/<ID>/` (default: `../mk-autoapply-data`, outside the git repository and public website build). No candidate may read another candidate's profile, answer bank, resumes, queues, company claims, evidence, or Chrome CDP user data.
3. **Zero Owner Fallback:** Missing candidate facts (country, state, work authorization, salary, demographics, resume path, cover-letter identity) return `None` / empty cleanly rather than falling back to the owner's personal defaults.
4. **Dry-Run Safety Gate:** Non-owner candidates (`MK-0002+`) remain restricted to dry-run / preparation mode unless `live_apply_allowed` is explicitly enabled and `authorization.json` is `approved` and unexpired. Any global `STOP` or per-candidate `STOP` file halts execution immediately.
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

## Private Operations Console & API

Start locally on `127.0.0.1`:

```bash
.venv/bin/python scripts/web/web_server.py --port 8787
```

Open `http://127.0.0.1:8787/dashboard` for live candidate readiness, onboarding (`POST /api/candidates`), pause/resume/stop/export actions (`POST /api/candidates/<id>/action`), and per-candidate JSON operational reports (`GET /api/candidates/<id>/report`). Public `web/dist/` static builds never contain `registry.sqlite` or candidate PII.
