# Semantic Forms

`core/forms/` implements the Agent-Browser-style snapshot approach directly on top of the
Playwright page MK AutoApply already controls — no additional browser, CLI or dependency.

## Snapshot (`core/forms/snapshot.py`)

`snapshot_page(page)` runs `SNAPSHOT_JS` in the existing page and returns a `FormSnapshot`:

- refs `@e1 … @eN` assigned in DOM order to interactive controls
  (`input:not(hidden)`, `select`, `textarea`, `button`, `[role=combobox|textbox|checkbox|radio|button|listbox]`, `contenteditable`);
- per element: role, accessible name, label (label[for], wrapping label, aria-label/labelledby),
  type, required, **has_value (bool) + value_length only — never the value**, options,
  validation message, aria-invalid, visible, enabled, frame, id/name/placeholder/autocomplete;
- `FormSnapshot` carries `url`, `generation`, `token`, `valid`, `invalidation_reason`, and
  `resolve(ref)` returns `None` once invalidated.

`SnapshotTracker` bumps the generation and invalidates older snapshots on `on_navigation`,
`on_reload`, `on_dom_mutation`, `on_modal`, `on_frame_change`, `on_conditional_field`.
Callers must check `tracker.is_current(snapshot)` / `refresh_needed(...)` before reusing refs.

## Field classification (`core/forms/classifier.py`)

Deterministic rules only (autocomplete → input type → label/name/id/placeholder patterns).
Canonical keys: `full_name, first_name, last_name, email, phone, address, location, country,
experience, education, skills, linkedin, github, portfolio, resume, salary, notice_period,
sponsorship, work_authorization, consent, custom_question`.

Sensitive keys (`salary, notice_period, sponsorship, work_authorization, consent,
custom_question`) are flagged; unknown fields get `needs_review=true` instead of a guess.
Buttons/links/hidden inputs are excluded.

## Status

- IMPLEMENTED and unit-tested (refs, privacy, invalidation on all six events, classification
  of 13 labelled cases, `snapshot_page` contract with a fake page).
- **Wired into `core/common/form_filler.py` behind `MK_SEMANTIC_FORMS=1`** (v1.0.40 working
  set): `fill_form_fields` is now a thin wrapper around `_fill_form_fields_impl` with the same
  signature. Flag off → identical behaviour (one branch, no snapshot work). Flag on → captures
  a pre-fill snapshot and audits a fresh post-fill snapshot via `core/forms/integration.py`,
  writing one JSON line per pass to `logs/forms/snapshot_audit.jsonl` (`MK_FORMS_AUDIT_DIR`
  overrides). The audit records classified controls, required controls still without a value,
  sensitive/unknown questions for review, and fields added/removed between snapshots. It never
  answers, fills, clicks, submits, or changes the returned `(ok, filled, skip_reason)`; audit
  failures are swallowed.
- **Real-DOM validation (headless Chromium, local fixture, no network/portal/candidate data):**
  snapshot on `tests/fixtures/forms/apply_form.html` → 15 controls; classification correct for
  first/last/email/phone/linkedin/country/salary/resume/consent + label-less react-select style
  combobox → `sponsorship`; fill with the flag on filled the form fields, left the required
  resume upload unfilled, and produced an audit record containing
  `unfilled_required: ["Upload resume *"]`, `sensitive: ["Expected salary (USD)"]`, with no
  personal values in the audit file and no submit event (`data-submitted` absent).
- **Live ATS page validation (read-only snapshot, headless Chromium, public posting
  `job-boards.greenhouse.io/anthropic/jobs/5437172008`, no login, nothing filled):**
  55 interactive controls, 35 classified, 0 unlabeled, 22 required, 25 sensitive, 21
  needs_review. Correctly resolved `First Name/Last Name/Email/Country/Phone/Attach(resume)/
  LinkedIn Profile`, `Do you require visa sponsorship?` (×2 widgets), `Will you now or in the
  future require employment visa sponsorship?`, `Do you have experience in Molecular Design?`,
  and the address question. Saved: `logs/forms/live_snapshot_ats.json`.
- Label-resolution improvement discovered on the live form: Greenhouse/react-select comboboxes
  often have no `for=`/`aria-label`; `SNAPSHOT_JS` now falls back to the nearest
  label/legend in an ancestor container that holds ≤ 4 controls (guarding against grabbing a
  label from the whole form — that bug was caught by the fixture test). P3 refinement: that
  container fallback now also skips `<label for="…">` elements bound to a *different* control
  (a sibling label used to bleed into label-less fields and could misclassify them).

## P3 — classification-assisted filling (`MK_SEMANTIC_FILL=1`, default OFF)

`core/forms/assist.py` + `form_filler.py`: when a control's own label is missing **or is only a
technical identifier** (its `name`/`id` attribute, e.g. `candidate_given`), the filler maps the
control to its snapshot element (DOM index + tag re-check), asks the deterministic classifier for
a canonical key, and substitutes the canonical question phrase for that key. Resolution then
runs through the **existing** `resolve_field_answer` pipeline (profile → verified answer bank →
policy/guards). The module never produces an answer value.

- Canonical key → phrase table (19 keys): `full_name→"Full name"`, `first_name→"First name"`,
  `last_name`, `email`, `phone`, `address`, `location`, `country`, `experience`, `education`,
  `skills`, `linkedin`, `github`, `portfolio`, `salary`, `notice_period`, `sponsorship`,
  `work_authorization`, `consent`. `resume` and `custom_question` are never mapped.
- Guards: valid snapshot; element visible+enabled; live DOM index and tag must still match the
  snapshot element; confidence ≥ 0.75; `needs_review`/`custom_question` never used; a readable
  existing label is never overridden; unresolved synthetic labels are skipped silently and are
  **not** recorded as unknown questions.
- `MK_SEMANTIC_FORMS=1` (audit) and `MK_SEMANTIC_FILL=1` are independent: the audit writes
  `logs/forms/snapshot_audit.jsonl`; fill-assist passes the pre-fill snapshot into the filler.
  With both off the behaviour is byte-for-byte the previous code path (one branch, no snapshot).
- Tests (`tests/test_semantic_fill_assist.py`, 9): flag parsing, wrapper wiring (snapshot passed
  only when fill flag on; audit only when audit flag on), confident vs unmatched/invisible/
  out-of-range/re-tagged elements, canonical phrases resolve from a real profile and fabricate
  nothing from an empty non-owner profile, and a **real-DOM** test (`tests/fixtures/forms/
  labelless_form.html`, headless Chrome): flag off → label-less input stays empty; flag on →
  filled with the profile's first name, unknown label-less input stays empty, unknown-question
  file not polluted, no submit event. Same fixture also verified with the local Chrome binary
  via the verification script (flag off filled=1, flag on filled=2, labelled `apply_form.html`
  unchanged at filled=6 both ways).
- Not done in this pass: no live portal fill with the flag on (campaign is STOPPED; owner
  approval needed), no model/AI escalation in this path (Stagehand stays a disabled-by-default
  policy wrapper, `core/automation/stagehand_assistant.py`), no caching of question mappings.
  Snapshots still store no personal values; caching of verified question mappings remains
  separate from personal answers (not implemented in this pass).

## Phase A/B observation run — v1.0.43 follow-up (2026-12-24)

`scripts/ops/bench_semantic_forms.py` → `docs/bench/semantic_forms_phase_ab.json` (isolated
Playwright Chromium profile, local synthetic 16-control ATS form, no candidate data, no model calls).

- **Phase A (flags OFF — runtime default):** snapshot 65 ms, deterministic classification 16/16
  correct (100 %), 0 wrong. The three open-ended controls (`How did you hear about us?`,
  `Cover letter`, `Preferred pronouns`) resolve to `custom_question` with `needs_review=true`
  (not guessed). Sensitive keys (`work_authorization`, `sponsorship`, `salary`, `notice_period`,
  `consent`) are flagged `sensitive=true`.
- **Phase B (`MK_SEMANTIC_FORMS=1` observation capture):** `core.forms.integration.capture` +
  `audit_snapshot` capture in 7.7 ms warm; classifications identical to Phase A; audit record
  contains counts only, no personal values. No fill/submit performed.
- **Promotion recommendation (unchanged):** keep `MK_SEMANTIC_FORMS`, `MK_SEMANTIC_FILL` and
  `MK_VERIFICATION_LEDGER` default-OFF in production. Phase B shows the snapshot/audit layer is
  classification-neutral (identical output, single-digit ms); enabling fill assistance still
  requires an approval run on a live synthetic submission with evidence comparison, because the
  risk lives in *acting* on classifications, not in computing them.
- **Stagehand (optional semantic assist):** offline validation in
  `docs/bench/stagehand_validation.json` (`scripts/ops/validate_stagehand.py`): SDK 4.5.0 only in
  `~/.mk-autoapply-eval/venvs/stagehand`; runtime gate reports `disabled_by_default` /
  `stagehand_not_installed_in_runtime`; the prompt contains only label/tag/type/required/options
  (canary value stripped); mock model output is filtered (low confidence, unknown ref and
  shell-like key rejected; restricted `allowed_keys` win); classifier exceptions return `{}`.
  Zero model spend; any real model call requires explicit enablement plus a paid provider key.
