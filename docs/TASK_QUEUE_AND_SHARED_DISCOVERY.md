# Durable Task Queue, Shared Discovery Sync & Privacy Audit

Additions continuing the multi-candidate upgrade (v1.0.40 working set).

## 1. Durable SQLite task queue (`core/orchestration/task_queue.py`)

- WAL-mode SQLite, atomic `BEGIN IMMEDIATE` claims, lease expiry, worker fencing.
- Task types: `DISCOVER_JOBS`, `NORMALIZE_JOB`, `MATCH_CANDIDATE`, `PREPARE_APPLICATION`,
  `VALIDATE_PROFILE`, `OPEN_APPLICATION`, `FILL_APPLICATION`, `REVIEW_APPLICATION`,
  `SUBMIT_APPLICATION`, `VERIFY_SUBMISSION`, `RECONCILE_UNKNOWN`, `CLOSE_BROWSER`,
  `CLEANUP_ARTIFACTS`.
- States: PENDING, CLAIMED, RUNNING, BLOCKED, PAUSED, RETRY_WAIT, REVIEW_REQUIRED,
  SUBMISSION_INTENT, SUBMISSION_UNKNOWN, CONFIRMED, FAILED, CANCELLED, EXPIRED.
- **Submission safety:** `mark_submission_intent()` persists durable intent before final submit.
  If a worker lease expires while in `SUBMISSION_INTENT` (or a submission task fails after intent),
  the task becomes `SUBMISSION_UNKNOWN` and is **never** retried automatically. Normal tasks requeue
  with attempt counting until `max_attempts`.
- Idempotency keys (`candidate:job:task-type`) prevent duplicate enqueue across workers.
- CLI:

```bash
.venv/bin/python scripts/ops/tasks.py --db logs/orchestrator/tasks.sqlite stats
.venv/bin/python scripts/ops/tasks.py --db ... enqueue SUBMIT_APPLICATION --candidate MK-0003 --job-id j1 --idempotency-key MK-0003:j1
.venv/bin/python scripts/ops/tasks.py --db ... list --status PENDING
.venv/bin/python scripts/ops/tasks.py --db ... reclaim-expired --apply
```

Tests: `tests/test_task_queue.py` (10 tests: atomic claim/fencing, retries, lease expiry,
submission-intent unknown, priority/candidate filter, cancel).

## 2. Shared discovery sync (`scripts/ops/shared_discovery_sync.py`)

- Reads owner + candidate ATS overflow queues (JSONL), normalises fields, dedupes by URL/title,
  ingests into the canonical registry's `shared_jobs` catalog (`--apply`) and optionally
  distributes to eligible candidates (`--distribute`, respects STOP/paused candidates).
- Dry-run default; prints loaded/ingest/distribution counts as JSON with `--json`.
- Applied on live: **1,224 public jobs loaded → shared catalog active_catalog=1000** in
  `~/mk-autoapply-data` (no distribution — both candidates stopped).
- Tests: `tests/test_shared_discovery_sync.py`.

## 3. Privacy exposure audit (`scripts/ops/privacy_audit.py`)

- Read-only scan of Git-tracked files + full history file list (never prints content/secrets).
- Detects tracked or historical `profile.json`, `answers.json`, `applications.csv`, resume PDFs,
  `knowledge/answers.json`, `knowledge/profile.json`, browser/session dirs, `.env*`, candidate dirs.
- Excludes `.example`/documented sample paths.
- Run: `.venv/bin/python scripts/ops/privacy_audit.py --json` (optional `--fail-on-exposure`).
- Live audit result:
  - `mk-autoapply-core`: clean (`exposed=False`, 0 tracked, 0 history by name patterns).
  - `mk-gmail-handler`: **exposed** — history contains `knowledge/answers.json`,
    `knowledge/profile.json`, and 6 résumé PDFs (resume history rewrite is still pending explicit
    owner authorization; no destructive rewrite performed).
- Tests: `tests/test_privacy_audit.py`.

## 4. Still deferred

- Wiring the task queue into the live supervisor loop/workers (module + CLI are ready; current
  supervisor still uses its own process lifecycle).
- Candidate schedule rows and shared-job distribution (both candidates are STOPped; distribution
  deliberately skipped).
- Owner MK-0001 registry migration; Git history rewrite; SmartApply final-submit fix; dashboard redesign;
  Selenium/native Playwright adapter layer.
