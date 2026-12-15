# ATS plugin specs

One capability sheet per ATS driver — the same "plugin spec" pattern AIHawk uses
(`src/aihawk/plugins/*.md`): what the board feeds, which URL shapes route here, what the
form looks like, how confirmation is detected, and where the driver lives. Keep this file
next to the driver when changing a selector or a flow.

Shared behaviour for every driver in this file (`core/platforms/ats/*`):

| Concern | Implementation |
|---|---|
| Persistent browser | one headed Chrome, CDP `127.0.0.1:9222` (`core/common/browser.py`) |
| Navigation | `goto_with_retry` (3 attempts, backoff) |
| Expired postings | `is_expired_posting()` → `skipped: expired_posting` before filling |
| Eligibility scan | `eligibility.scan_page()` → `logs/eligibility_scan.jsonl`; skip only with `MK_ELIGIBILITY_SKIP=1` |
| Form fill | `fill_form_fields()` (shared): keyboard react-select pick, verified text fill, `(required)` label cleanup |
| Blank required guard | `first_empty_required()` → `skipped: required_field_empty: <question>` (no wasted submit) |
| Protected questions | `guards.py` — self-ID / work auth / salary / consent / legal / export-control only from the curated answer bank or a deterministic policy rule |
| Confirmation | driver regex/URL check; evidence screenshot saved by `evidence.save_submission_evidence()` to `logs/evidence/` |
| Ambiguity | unknown/no-confirmation outcomes are never retried (`run.py` excludes them) |

---

## Greenhouse — `core/platforms/ats/greenhouse.py`

- **Discovery**: `https://boards-api.greenhouse.io/v1/boards/{token}/jobs` (optionally
  `?questions=true` for the field list). Also driven from `grnh.se` short links and
  `?gh_jid=` embeds on company careers sites.
- **URL shapes**: `job-boards.greenhouse.io/{co}/jobs/{id}`, `boards.greenhouse.io/{co}/jobs/{id}`,
  `grnh.se/{token}` (redirects), `#grnhse_iframe` embeds (`Routed` to the FrameLocator root).
- **Form**: classic IDs `#first_name #last_name #email #phone` + React remix board. Modern
  boards render questions as `input[role=combobox]` react-selects inside a tall iframe that
  never satisfies Playwright stability checks — the filler uses the keyboard path
  (focus → ArrowDown → option → Enter, type-to-filter fallback) and verifies the selection
  via `.select__single-value`.
- **Quirks**: Chrome autofill can concatenate `#first_name` (`KAZIKazi`) → verified fill;
  `School*` autocomplete lists are incomplete for Indian institutions (falls back to "Other"
  or records unknown); a picker may only offer US/Canada (→ honest `Outside US (India)` +
  `required_field_empty` skip).
- **Submit**: `#submit_app`, `button[type=submit]` with "Submit application"; confirmation
  regex on body text or `confirmation` in URL → `greenhouse_submitted`.
- **Evidence**: screenshot on `greenhouse_submitted`.

## Lever — `core/platforms/ats/lever.py`

- **Discovery**: `api.lever.co/v0/postings/{company}?mode=json`; apply URLs
  `jobs.lever.co/{co}/{uuid}` auto-suffixed with `/apply`.
- **Form**: `input[name=name]`, `input[name=email]`, `input[name=phone]`, `input[type=file]`,
  custom questions rendered as textareas/inputs; submit `#btn-submit`.
- **Confirm**: `lever_submitted` (post-submit text/URL check). `lever_unknown_result` stays
  ambiguous and is never retried.
- **Quirks**: 404 pages ("job posting you're looking for might have closed") → `expired_posting`.

## Ashby — `core/platforms/ats/ashby.py`

- **Discovery**: `https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true`.
- **URL shapes**: `jobs.ashbyhq.com/{co}/{uuid}` → `/application`.
- **Form**: `_systemfield_name/email/phone`, then shared filler; `submit` button
  "Submit Application".
- **Confirm**: `/submitted` URL or confirmation text → `ashby_submitted`; disappearing submit
  button with confirmation words → `ashby_submitted_button_gone`; otherwise
  `ashby_unknown_result_after_submit` (ambiguous, excluded from retries).
- **Quirks**: the server's generic "Your form needs corrections" is now pre-empted by the
  shared blank-required check; forms that still pass it and fail are a known open item.
- **Evidence**: screenshot on both submitted paths.

## Workable — `core/platforms/ats/workable.py`

- **URL shapes**: `apply.workable.com/{co}/j/{id}/` → `/apply/`.
- **Form**: `input[name=firstname]`, shared filler; apply button
  `a[data-ui=overview-apply-now]`.
- **Confirm**: weak/no consistent confirmation text — `workable_no_confirmation` is treated as
  ambiguous and never retried. Evidence screenshot saved on `workable_submitted`.

## MyGreenhouse — `core/platforms/mygreenhouse/driver.py`

- **Portal**: `my.greenhouse.io` native applications (profile + per-job questions).
- **Form**: scoped `form#application-form`, React-Select comboboxes, Google-Places location
  polling, `<fieldset>` multi-checkbox groups.
- **Quirks**: `School*` autocomplete (88 skips since 12-14), identity-verification attestations
  (left to a human), salary expectation question (needs an answer-bank entry).

---

## Routing

`core/platforms/ats/overflow.py::classify_ats` maps a URL to a driver:
`greenhouse.io` / `gh_jid=` / `grnh.se` → greenhouse, `lever.co` → lever, `ashbyhq.com` → ashby,
`workable.com` → workable, plus classification for teamtailor/breezy/smartrecruiters/bamboohr
(discovery-only until a driver exists).

## Adding or changing a driver

1. Add/update the spec section here first (discovery, URL shapes, form quirks, confirm).
2. Implement in `core/platforms/ats/<name>.py` using the shared helpers above.
3. Add a unit test with a fake page (no live browser) and one dry-run against a live posting.
4. Record the capability in `docs/PLATFORM_STATUS.md` and `CHANGELOG.md`.
