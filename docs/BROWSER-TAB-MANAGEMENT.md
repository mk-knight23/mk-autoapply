# Browser tab lifecycle & TabManager (V1)

Problem: the V1 automation attaches to one long-lived Chrome over CDP and several code paths
opened pages without registration, bounds or cleanup — "domain tabs" lived forever, driver
`new_page()` replacements were untracked, workers could reuse or close another worker's tab via
bare `context.pages` matching, and nothing enforced a ceiling on open automation tabs.

## Audit — tab creation paths & leaks found

| Path | Issue |
|---|---|
| `core/common/browser.py: get_context` / `_pick_or_open_tab` | Tabs created with `context.new_page()` had no registry or limits. `tab_domain` tabs were reused by URL match and **never closed** (leak: one permanent tab per domain per run history). `context.pages[0]` fallback could hijack an unrelated tab. |
| `core/common/browser.py` created-tab cleanup | Closed only `page`; if a driver replaced its page object (ZipRecruiter does `page.context.new_page()` after a closed tab), the replacement was never tracked/closed. |
| `core/platforms/ziprecruiter/driver.py` (lines ~1325/1334/1363/1393) | `page = page.context.new_page()` after closed-tab errors — replacement tab leaks (original handle already closed). |
| `core/platforms/indeed/driver.py` | `apply_tab` + offsite `_off_tab` are closed in `finally` (good) but unregistered; the sticky-popup sweep closes every new page (`_stray`) including tabs created concurrently by other workers, and popups opened via `target=_blank` during SmartApply are not centrally tracked. |
| `core/platforms/portal_handoff.py` | Handoff popup tab (`_await_apply_tab`) is driven then left to the caller; no central popup/ownership tracking. |
| `core/runner/workers.py: naukrigulf` | Creates `ctx.new_page()` per pass and closes in `finally` (no leak) but unregistered/unlimited. |
| `scripts/run.py: wellfound direct` | `page.context.new_page()` + `finally: _tab.close()` (no leak), unregistered. |
| `core/orchestration/supervisor.py` | No periodic tab lifecycle sweep existed. |

## Implementation

- **`core/browser/tab_manager.py`** (new) — `TabManager` + `TabLimits` + `TabRecord` + `TabState`:
  - cross-process registry at `<root>/logs/browser/tabs.json` (advisory file lock + atomic
    replace); every tab record stores: `tab_id`, `candidate`, `port`, `target_id`, `worker_id`,
    `task_id`, `platform`, `job_id`, redacted `url`, `purpose`, `state`, `stage`, owner lease
    (`owner`, `lease_expires_at`, 90 s heartbeat), `reusable`, `protected`, `submission_pending`,
    `manual_review`, `close_reason`, timestamps;
  - identity proof: tabs get `window.name = "mk-tab:<tab_id>"` (survives navigation, readable from
    any attached process) and a best-effort CDP `targetId` — reuse/cleanup never relies on URL
    matching alone;
  - operations: `register_tab`, `admit_new_tab`, `claim_tab`, `release_tab`, `mark_active`,
    `mark_completed`, `mark_failed`, `mark_protected`, `mark_submission_pending`,
    `mark_manual_review`, `heartbeat`, `close_tab`, `close_completed_tabs`,
    `close_abandoned_tabs`, `close_idle_tabs`, `cleanup_orphan_tabs`, `find_reusable`,
    `claim_reuse`, `keep_warm`, `classify`, `watchdog_sweep`, `enforce_tab_limits`,
    `get_tab_statistics`, `list_tabs`, `shutdown`;
  - `TabState`: ACTIVE / COMPLETED / FAILED / IDLE / ABANDONED / BLANK / POPUP / MANUAL_REVIEW /
    SUBMISSION_PENDING / PROTECTED / CLOSED;
  - fail-open: registry errors are swallowed so a manager bug can never break an application run.
- **Limits** (`TabLimits`, env `MK_TAB_*` or `<root>/logs/browser/limits.json`): defaults
  `max_application_tabs_per_candidate=2`, `max_discovery_tabs_per_candidate=1`,
  `max_regular_tabs_per_candidate=3`, `max_temporary_popups_per_candidate=1`,
  `max_concurrent_browser_candidates=2`, `max_global_regular_tabs=6`, `max_global_managed_tabs=8`,
  `monitor_interval_seconds=15`, `unclaimed_tab_timeout_seconds=120`,
  `blank_tab_timeout_seconds=15`, `idle_browser_timeout_seconds=600`,
  `browser_memory_warning_mb=2500`, `browser_memory_critical_mb=3000`. Admission refuses (raises
  `RuntimeError: tab limit reached (...)`) after first reclaiming terminal/abandoned tabs.
  The live runtime overrides application=3 and regular=4 in `logs/browser/limits.json` to match
  its existing authorised concurrency (3 apply tabs + 1 discovery worker) — campaign limits
  themselves are unchanged.
- **`core/common/browser.py`** — `get_context` now acquires tabs through the manager: registry-proven
  IDLE tab reuse first (matched by `window.name` marker, same candidate), admission check before
  `new_page()`, registration on create, refresh of the redacted URL on exit, and guaranteed
  `finally` cleanup: clean tab becomes the candidate's single warm idle reusable tab (max 1) or is
  closed; exceptions always close the tab and propagate unchanged; repeated closes are idempotent.
- **`core/orchestration/supervisor.py`** — `_tab_hygiene()` runs `watchdog_sweep(apply=True)`
  every `monitor_interval_seconds` (default 15 s) and logs closed tab ids/reasons.
- **`scripts/ops/browser_manager.py`** — CLI: `status`, `tabs`, `inspect`, `cleanup --dry-run|--apply`,
  `close-idle`, `stats`, `doctor`; options `--candidate`, `--root`, `--port`, `--profile`,
  `--all-managed`, `--json`. Cleanup closes **only** registry tabs in closable states with a free
  lease (via Playwright page or CDP `/json/close/<targetId>`), reports tabs before/after, memory
  before/after, preserved and needs-review lists, elapsed time. Unregistered / personal / profile /
  active / protected tabs are never closed.

## Watchdog policy

| State | Action |
|---|---|
| COMPLETED / FAILED | close immediately (`terminal_state`) |
| BLANK (about:blank / newtab, unleased ≥15 s) | close (`blank_timeout`) |
| ABANDONED (unleased/expired lease ≥120 s) | close (`unclaimed_timeout`) |
| IDLE (unowned reusable ≥120 s since last activity) | close (`idle_timeout`) |
| ACTIVE (valid lease) | never closed by age alone — requires heartbeat expiry + timeout |
| SUBMISSION_PENDING / MANUAL_REVIEW / PROTECTED | never auto-closed |

## Verification

- `tests/test_tab_manager.py` (25 tests): registration/redaction/identity marker, exclusive leases
  with expiry, per-candidate + global limits, admission reclaim, single warm tab, cross-process
  reuse via marker (other candidate rejected), watchdog policies incl. protected states and dry
  sweep, 100 sequential applications leave 0 open tabs, 500 synthetic pages on one tab stay at 1
  open tab, 1000 duplicate skips create no tabs, orphan prune, `get_context` wiring (register,
  warm keep, reuse, exception cleanup, refusal at limit).
- `tests/test_browser_manager_cli.py` (6 tests): live-target classification (registered, blank,
  automation-unregistered-needs-review, profile/personal, unknown), cleanup dry-run, status JSON,
  cleanup `--apply` closes a COMPLETED registry tab via CDP close, doctor unreachable CDP rc=1.
- `tests/test_tab_manager_chrome.py` (opt-in `MK_BROWSER_TESTS=1`): real temporary Chrome on port
  9333 — tab registered, warm IDLE tab reused by second `get_context`, watchdog closes it,
  temporary Chrome shut down. Passed in 4.5 s.
- Full dev suite: **680 tests OK (26 skipped)** (was 648).

## Status labels

- IMPLEMENTED + LOCALLY VERIFIED: TabManager registry/admission/leases/reuse/watchdog, browser.py
  wiring, supervisor sweep hook, CLI cleanup/report, limits (env + per-root JSON).
- REAL CHROMIUM VERIFIED (isolated temp Chrome): registration, reuse, watchdog close, shutdown.
- NOT YET WIRED: platform-driver extra `new_page()` calls (ZipRecruiter replacement tabs, Indeed
  SmartApply popups, NaukriGulf pass tabs) still bypass the manager and are not registered;
  `mark_submission_pending` / `mark_protected` are available API but submit paths do not call them
  yet (in-flight submission tabs are protected in practice by their active lease). Idle-browser
  shutdown / memory governor recycling states remain the existing `browser_hygiene` +
  `ResourceGovernor` behaviour. Live supervisor picks up `_tab_hygiene()` on its next STOP
  handoff; until then run the CLI watchdog manually.
