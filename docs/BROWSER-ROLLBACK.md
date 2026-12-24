# Browser Rollback (V1.0.43)

Everything in this pass is reversible without touching Google Chrome, candidate data or the
live campaign (which stays STOPPED).

## 1. Operating mode / engine controls

```bash
# roll back the most recent change (mode, enable/disable, family toggle, preference)
.venv/bin/python scripts/ops/browser_modes.py restore

# or set explicitly
.venv/bin/python scripts/ops/browser_modes.py mode auto
.venv/bin/python scripts/ops/browser_modes.py allow-chrome on
.venv/bin/python scripts/ops/browser_modes.py allow-chromium on
.venv/bin/python scripts/ops/browser_modes.py enable lightpanda
```

`logs/browser/engine_config.json` keeps the last 10 configurations (`previous[]`). Removing the
file restores defaults (`mode: auto`, Chrome allowed). Dashboard equivalent:
`POST /api/browser/restore`. Environment overrides (`MK_BROWSER_MODE`, …) vanish with the
process; they never touch the file.

## 2. Engine qualification

```bash
.venv/bin/python scripts/ops/engine_admin.py demote obscura   # back to BENCHMARK_REQUIRED
.venv/bin/python scripts/ops/engine_admin.py list             # verify state
```
If `~/.mk-autoapply-eval/state/qualification.json` is lost, all benchmark-required engines
return to `BENCHMARK_REQUIRED` (the safe default) and discovery stays browserless/API-first.

## 3. Tab registry

```bash
.venv/bin/python scripts/ops/browser_manager.py status --root <root> --json
.venv/bin/python scripts/ops/browser_manager.py repair --root <root>            # dry-run
.venv/bin/python scripts/ops/browser_manager.py repair --root <root> --apply    # verified targets only
```
A corrupted registry is never discarded: the original is copied to
`logs/browser/tabs.json.corrupt-<ts>` and `recovery.needs_repair` blocks new admissions until
repaired. Protected/submission-pending tabs stay protected through any rollback.

## 4. Code rollback

* Development repo is uncommitted on top of `cae3a02` (v1.0.42):
  `git status --short`, `git checkout -- <paths>` for tracked edits, delete untracked files
  listed by `git status --short | grep '^??'`.
* Live runtime was **not** modified. `docs/SYNC-PLAN.md` lists every file a future sync would
  add/change plus the protected paths; applying it is a separate, owner-approved action.
* Google Chrome install, personal Chrome profile and the automation profile
  (`~/.mk-autoapply-live/user_data`) were never touched; no engine was installed into it.

## 5. Reverting the operating-mode feature entirely

Set `mode: auto`, `allow_google_chrome: true`, `allow_chromium_family: true`, re-enable engines
and demote non-Chrome engines — behaviour then equals v1.0.42 (Chrome CDP for all browser work,
browserless API discovery). The added modules (`browser_config.py`, `engine_inventory.py`,
`engine_metrics.py`, `tab_registration.py`, `browser_fallback.py`, `chrome_independence.py`,
`playwright_browsers.py`) are additive; the router/registry/manager keep their old contracts
when the config is at defaults.

## 6. Signals that a rollback is needed (dashboard alerts)

`tab_registry_corrupted`, `unverified_submission_states`, `expired_worker_leases`,
`engine_orphans`, `engine_repeatedly_failing`, `engine_installed_but_unused` — all read-only
detectors in `scripts/web/browser_intel_data.py::build_engine_management`.
