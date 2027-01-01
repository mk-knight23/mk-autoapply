# Application Accuracy, Form Checking & Verification Report

## 1. Required Field & Verification Upgrades

- **Radio Group & Checkbox Validation (`core/common/form_filler.py`)**:
  - Updated `_EMPTY_REQUIRED_JS` (used by `first_empty_required()`) so visible required radio groups (grouped by `name` or enclosing fieldset/question container) and required checkboxes are validated alongside text inputs, textareas, selects, and React-Select comboboxes before attempting submission.
  - Preserved `<input type="file">` / hidden exclusion to avoid false positives on custom dropzone upload components.
- **Unified Post-Submit Ledger & Tab Lock Resolution (`core/common/lifecycle.py`, `ashby.py`, `mygreenhouse/driver.py`)**:
  - Extracted `finalize_submission_outcome(baseline, page, *, platform, status, reason)` so both `verify_post_submit_outcome()` and custom poll loops (`ashby.py`, `mygreenhouse/driver.py`) consistently record verification outcomes into `MK_VERIFICATION_DIR` when ledger is enabled AND release/update `submission_pending` tab protection via `resolve_submission_tab()`.
- **Role & Eligibility Accuracy (`target_roles.py`, `discovery_store.py`, `eligibility.py`, `scrape_remote_boards.py`)**:
  - Replaced loose substring matches (`in` on phrases > 3 chars or `"ai" in lowered`) with `(?<![a-z0-9])...(?![a-z0-9])` word-boundary regex matching so `"Credit Analyst"` no longer matches `"IT Analyst"` and `"Email Operations"` no longer matches `"AI"`.
  - Extended `eligibility.py` regexes for `"Prompt Engineer"` and `"AI Researcher"` roles while retaining seniority and citizenship/clearance safeguards.
- **Canonical Normalization & Change Fingerprinting (`core/discovery/schema.py`, `overflow.py`)**:
  - Fixed relative path joining via `urllib.parse.urljoin`.
  - Included `location`, `requisition_id`, `salary`, `employment_type`, and `description[:400]` in `NormalizedJob.content_hash`.
  - `record_overflow_urls()` normalizes URLs via `normalize_public_job_url()` so tracking-parameter duplicates (`utm_*`, `ref`, trailing slashes) do not enter `ats_overflow.jsonl`.
