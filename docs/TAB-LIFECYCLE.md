# Tab Lifecycle (V1.0.43)

`core/browser/tab_manager.py` is the single cross-process registry for automation tabs
(`logs/browser/tabs.json`, advisory file lock, atomic replace).

## Lifecycle states

`RESERVED` (atomic admission slot) → `ACTIVE` → `IDLE` (reusable, one warm tab per candidate)
/ `COMPLETED` / `FAILED` / `ABANDONED` / `BLANK` / `POPUP` / `MANUAL_REVIEW` /
`SUBMISSION_PENDING` / `PROTECTED` → `CLOSED`.

## What changed in this pass

### 1. Every driver-created page is registered
`core/common/tab_registration.py`:
* `managed_new_page(context, kind, platform, origin)` — atomic admission + create + register
  (`reserve_tab` → `new_page` → `register_tab(reservation=...)`); raises `RuntimeError` when
  admission is refused.
* `new_driver_tab(context, old_page=...)` — releases the dead tab it replaces, then creates a
  registered replacement; returns `None` when refused.
* `adopt_page` / `adopt_new_pages` — register driver popups/windows immediately (idempotent;
  `parent_tab_id` recorded for popups).
* `driver_tab(page, ...)` — context manager: adopt → yield → release/close (never closes
  protected tabs).
* `tab_is_protected(page)` — true for SUBMISSION_PENDING / PROTECTED / MANUAL_REVIEW or flagged.

Wired call sites: ZipRecruiter replacement tabs (4), Indeed apply tab + offsite direct tab +
apply popups, NaukriGulf per-pass tab, Wellfound direct tabs (`scripts/run.py`), builtin driver
popup tab, portal handoff popup tab, `get_context` main path.

### 2. Submission protection (all submission paths)
`core/common/lifecycle.py`:
* `capture_submission_baseline(...)` (called by every driver immediately before the Submit
  click) now calls `mark_submission_pending(tab_id)` → tab state `SUBMISSION_PENDING`,
  lease refreshed, dependent children (popups with `parent_tab_id`) marked `PROTECTED`.
* `verify_post_submit_outcome(...)` now calls `resolve_submission(tab_id, status, reason)`:
  * `submitted` → `COMPLETED` (closable), children unprotected;
  * ambiguous (`submission_unknown`, `blocked`/`captcha_after_submit`,
    `needs_review`, `*_no_confirmation`, `*_email_verification_required`,
    `modal_incomplete*`, `timeout_after_submit`, `unknown_result`) → stays `PROTECTED`
    (`stage=needs_reconciliation`, `manual_review=True`) — never auto-closed, never retried;
  * `failed` / other → protection released → `FAILED` (closable).
* drivers that implement their own confirmation loop (mygreenhouse, ashby, indeed, direct
  generic) now wrap `apply_to_job` / `apply_generic_form` with a public wrapper that calls
  `resolve_submission_tab` on the returned status.

### 3. Fail-safe behavior (replacing fail-open)
| Path | Before | Now |
|---|---|---|
| admission (`admit_new_tab`) | `(True, "fail_open")` on any registry error | `(False, "admission_unavailable:<Exc>")` |
| corrupted registry | silently empty state, unlimited capacity assumed | original preserved as `tabs.json.corrupt-<ts>`, `recovery.needs_repair=true`, admission refused until repaired |
| cleanup / watchdog / close | could be reached for protected tabs via `release_tab(close=True)` / `close_tab` | `UNCLOSABLE_STATES` + flags refuse closing unless `force=True` |
| registry lock held by another process | blind `new_page()` | admission/creation wrapped in atomic reservation; refusal → driver stops that pass |

`registry_recovery()` reports the corruption/repair state; `repair_registry(apply=False, pages=...)`
reconstructs only from pages whose `window.name == "mk-tab:<id>"` marker proves ownership
(reconstructed tabs are non-reusable IDLE records).

CLI: `.venv/bin/python scripts/ops/browser_manager.py repair --root <root> [--apply] [--json]`.

### 4. Atomic cross-process capacity
`reserve_tab(purpose, ttl=30)` performs limit check **and** inserts a `RESERVED` record under
the registry lock; `register_tab(..., reservation=token)` converts that record into the real
tab; `release_reservation(token)` frees it on failure. Expired reservations stop counting.

### 5. Stale worker leases (fencing)
* `claim_tab` ignores a lease whose `owner_pid` is no longer alive (PID liveness check).
* `classify` treats a dead owner as unleased, so the watchdog can reclaim the tab after the
  unclaimed timeout.

## Limits (unchanged defaults, live overrides preserved)

application 2 / discovery 1 / regular 3 / popup 1 per candidate; global regular 6; global
managed 8; unclaimed timeout 120 s; blank timeout 15 s; idle browser 600 s. Env `MK_TAB_*` or
`<root>/logs/browser/limits.json` overrides are untouched (`~/.mk-autoapply-live` keeps app=3,
regular=4).

## Watchdog

`watchdog_sweep()` runs in the supervisor (`_tab_hygiene`, every `MK_TAB_MONITOR_INTERVAL_SEC`)
and the hourly hygiene cron. It never closes `PROTECTED` / `SUBMISSION_PENDING` /
`MANUAL_REVIEW` tabs and reports them in `protected`.

## Tests

`tests/test_tab_lifecycle_p0.py` (18 tests): corruption preservation + repair, fail-safe
admission, reservations and limits, lease fencing, submission protection (watchdog, close,
children), resolution outcomes, driver registration helpers, lifecycle wiring.
Existing `tests/test_tab_manager.py` (25 tests) still passes unchanged.
