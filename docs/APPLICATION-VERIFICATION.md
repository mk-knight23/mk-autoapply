# Application Verification

`core/verification/ledger.py` separates *execution* (a Submit click) from *confirmation*
(fresh evidence that matches the current candidate, job and attempt), adopting the
SolidWorks automation-skill verification principle without any CAD dependencies.

## Flow

1. `SubmissionIntent` recorded **before** the final click: candidate_id, job_id, employer_id,
   attempt_id, resume_version, answer_version, worker_id, browser_identity, url, platform,
   timestamp. Persisted append-only to `intents.jsonl`.
2. `classify_outcome(intent, evidence, validation_failed=..., pre_submit_error=...,
   explicit_rejection=..., reconciliation_attempted=...)` returns an `OutcomeDecision`.
3. Outcome appended to `outcomes.jsonl` (append-only; latest row wins in `latest_state`).

## Evidence validation (`validate_evidence`)

- kinds: strong — `confirmation_page`, `application_id`, `employer_history`, `email_receipt`,
  `http_confirmation`; weak — `screenshot`, `page_text` (never sufficient to confirm).
- rejected when: unknown kind, attempt/candidate/job mismatch, missing capture time, or
  captured more than 2 s before the intent timestamp (**stale evidence from a previous
  attempt is rejected**).

## States

| State | Meaning | Retry? |
|---|---|---|
| `CONFIRMED` | fresh strong evidence matching candidate+job | no |
| `FAILED_BEFORE_SUBMIT` | pre-submit error | yes |
| `VALIDATION_FAILED` | form validation failed | yes |
| `SUBMISSION_UNKNOWN` | submit attempted, no confirming evidence yet | **never** |
| `RECONCILIATION_REQUIRED` | reconciliation ran, still no confirmation | **never** |
| `MANUAL_REVIEW` | explicit rejection / contradictory evidence | **never** |

`retry_allowed(state)` is true only for `FAILED_BEFORE_SUBMIT` and `VALIDATION_FAILED`.
`pending_reconciliation(ledger_dir)` lists attempts whose latest state is not confirmed and
not a pre-submit failure — the reconciliation review queue.

## Existing unresolved case

MK-0003 Elastic (`submission_unknown`) was **not** touched or retried. It is exactly the
class of record this ledger models (`SUBMISSION_UNKNOWN` → reconcile via employer application
history / confirmation email → `CONFIRMED` or `RECONCILIATION_REQUIRED` / `MANUAL_REVIEW`).

## Status

IMPLEMENTED, LOCALLY VERIFIED (unit tests: pre-submit retryability, staleness/mismatch
rejection, screenshot-alone refusal, rejection → manual review, append-only ledger +
pending reconciliation).

## P3 — wired into the shared post-submit funnel (`MK_VERIFICATION_LEDGER=1`, default OFF)

`core/common/lifecycle.py` is the single funnel every driver uses before/after the Submit click
(`capture_submission_baseline` → click → `verify_post_submit_outcome`, 12 call sites across ATS,
Indeed/Dice/BuiltIn, MyGreenhouse and direct generic driver). With `MK_VERIFICATION_LEDGER=1`:

- `capture_submission_baseline(...)` records a `SubmissionIntent` **before** the click (url from
  the page, `attempt_id` kept on `SubmissionBaseline.attempt_id`).
- `verify_post_submit_outcome(...)` keeps its exact signature/return `(status, reason)`; it
  delegates to `_verify_post_submit_outcome_impl` (unchanged logic) and then appends the outcome
  to the ledger: `submitted` → fresh `confirmation_page` evidence → `CONFIRMED`;
  `failed` (visible validation error) → `VALIDATION_FAILED` (retryable); `submission_unknown`,
  `blocked` (CAPTCHA after submit), `skipped` (email verification) → `SUBMISSION_UNKNOWN`
  (never auto-retry; shown in `pending_reconciliation`).
- Ledger directory: `MK_VERIFICATION_DIR` or `logs/verification` (append-only
  `intents.jsonl` / `outcomes.jsonl`).
- Default off: with the flag unset no files are written and the flow is identical. Ledger
  exceptions are swallowed — verification can never break a submission.
- Tests: `tests/test_verification_ledger_wiring.py` (6): flag off writes nothing; flag on records
  intent before and `CONFIRMED` after (`pending_reconciliation` empty); unknown → 
  `SUBMISSION_UNKNOWN` in the review queue; validation failure → `VALIDATION_FAILED` retryable;
  ledger write failures don't change the result; evidence is fresh and attempt-bound.
- Not done in this pass: enabling the flag in the live campaign config (campaign STOPPED; owner
  decision), passing `candidate_id`/`job_id`/`platform` from drivers into the intent (currently
  url + attempt id + platform from the verifier), and wiring `pending_reconciliation` into the
  dashboard/review queue. Drivers still record their own `applications.csv` rows; the ledger is
  additive evidence, not a replacement.
