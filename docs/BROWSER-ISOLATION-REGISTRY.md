# Browser profile registry, session identity and the bounded slot pool

Operator reference for the multi-candidate browser layer added in the browser-upgrade pass.
All state lives under one data root (default `~/mk-autoapply-data`).

## One table, five candidates

`registry.sqlite → browser_profiles` is the authoritative record of which candidate owns which
browser. `BrowserProfileRegistry.sync()` creates/refreshes one row per registered candidate from
`candidates` + the workspace, preserving runtime fields.

Columns: candidate id/name, engine, mode, executable, `user_data_directory`, `cdp_host`,
`cdp_port`, `browser_pid`, `process_start_time`, `profile_color`, `profile_label`,
`browser_status`, `authentication_status`, `verified_account_identity`, `last_identity_check`,
`last_activity`, `last_healthy_at`, `current_task`, `open_tabs`, `memory_usage_mb`,
`restart_count`, `failure_count`, `execution_lock`, `suspended`, `last_error`, `updated_at`.

Current mapping: MK-0002 → 9223 Blue · MK-0003 → 9224 Green · MK-0004 → 9225 Gold ·
MK-0005 → 9226 Red · MK-0001 → 9222 (legacy owner, `suspended=1`, excluded).

## Validation findings (`browser_ops.py validate`)

| Code | Severity | Meaning |
|---|---|---|
| `duplicate_port` | block | two rows share a CDP port |
| `duplicate_user_data_dir` | block | two rows share a user-data directory |
| `non_owner_default_port` | block | non-owner assigned the owner port 9222 |
| `owner_profile_conflict` | block | personal Chrome directory |
| `user_data_symlink` | block | directory (or an ancestor) is a symlink |
| `user_data_dir_missing` | block | directory does not exist |
| `browser_executable_missing` | block | recorded executable is gone |
| `cdp_owned_by_other_profile` | block | the Chrome on that port runs another profile |
| `pid_process_mismatch` | block | recorded PID is alive but is not the port owner |
| `account_mismatch` | block | signed-in account is not the candidate's |
| `shared_authenticated_account` | block | same account authenticated in two candidates |
| `suspended` | block | candidate browser suspended |
| `pid_stale` / `browser_not_running` / `identity_unverified` | warn | informational |

## Session readiness matrix

`core/browser/session_matrix.py` probes Gmail / LinkedIn / Indeed in a disposable tab
(closed immediately; a Chrome is never left with zero page targets) and classifies each portal
into `PROFILE_MISSING · BROWSER_READY · LOGIN_REQUIRED · AUTHENTICATED · ACCOUNT_MISMATCH ·
SESSION_EXPIRED · VERIFICATION_REQUIRED · PROFILE_INCOMPLETE · READY · BLOCKED`.
Results persist to `logs/browser/session_matrix.json` and the Gmail identity is written into
`browser_profiles.authentication_status`.

## Live dispatch gate (`core/candidates/live_gate.py`)

`scripts/run.py --send` refuses (rc 2) when either:
- `browser_account_mismatch:<account>` (or another identity blocker), or
- `candidate_profile_incomplete:profile_<fact>,...` — name/email/phone/location/experience/
  education/skills/résumé/non-draft status.

Dry runs still work for preparation. Gates never edit consent/authorization.

## Resource modes and slots (`core/orchestration/browser_pool.py`)

| Mode | Slots (NORMAL) | ELEVATED | HIGH | CRITICAL |
|---|---|---|---|---|
| economy | 1 | 1 | 0 | 0 |
| balanced (default) | 2 | 1 | 0 | 0 |
| maximum | ≤4 (≤45% RAM ÷ 1.6 GB) | 2 | 1 | 0 |

Pressure state derives from `core/orchestration/resources.py` (green/yellow/orange/red) plus swap
growth ≥ 64 MB/min → ELEVATED. Escalation is immediate; de-escalation waits a 120 s cooldown so
the mode cannot flap. Slot leases are files
`logs/browser/slots/slot-<n>.lease` created with `O_EXCL`; dead-PID leases are reclaimed;
`last_grant.json` drives fair ordering; one candidate may hold at most one slot.

## Commands

```bash
cd ~/Documents/ChatGPT/MK-AutoApply/mk-autoapply-core
.venv/bin/python scripts/ops/browser_ops.py profiles
.venv/bin/python scripts/ops/browser_ops.py validate
.venv/bin/python scripts/ops/browser_ops.py sessions          # live probe + persist matrix
.venv/bin/python scripts/ops/browser_ops.py auth-check MK-0002
.venv/bin/python scripts/ops/browser_ops.py memory
.venv/bin/python scripts/ops/browser_ops.py tabs
.venv/bin/python scripts/ops/browser_ops.py mode balanced     # economy | balanced | maximum
.venv/bin/python scripts/ops/browser_ops.py pool
.venv/bin/python scripts/ops/browser_ops.py launch MK-0002
.venv/bin/python scripts/ops/browser_ops.py stop MK-0002 --dry-run
.venv/bin/python scripts/ops/browser_ops.py suspend MK-0002
.venv/bin/python scripts/ops/browser_ops.py pause MK-0002      # writes <ws>/PAUSE (not STOP)
.venv/bin/python scripts/ops/browser_ops.py readiness
.venv/bin/python scripts/ops/browser_ops.py health
.venv/bin/python scripts/ops/browser_ops.py benchmark
.venv/bin/python scripts/ops/candidate_pool_runner.py --candidates MK-0003 --limit 10 --send --reservations
.venv/bin/python scripts/ops/browser_upgrade_report.py
```

## Pitfalls found live

- **A CDP Playwright session that calls `browser.close()` kills the candidate Chrome.** The old
  ad-hoc `tidy_tabs.py` did this after every batch, taking down profiles 9223/9225/9226. Use
  `candidate_pool_runner.py` (TabManager reclaim) or `browser_ops.py stop` (ownership-verified).
- **A Chrome with zero page targets rejects `connect_over_cdp`** ("Browser context management is
  not supported"). Close probe tabs only after ensuring at least one page target remains.
- **macOS `ps` truncates long command lines** — pass `-ww` or you miss `--user-data-dir=` and
  mis-count memory/ownership.
- **`ps -o rss=,command=` has two fields, not four** — parse `rss, command` with `split(None, 1)`.
- **Session cookies without `max-age` vanish when the browser closes**; the session-restoration
  benchmark therefore sets `max-age=86400`.
- **The Playwright browser bundle lives at `~/.mk-autoapply-eval/browsers`** on this host; the
  default cache is incomplete. Set `PLAYWRIGHT_BROWSERS_PATH` for headless-ephemeral tests.

## Ghost tabs and the human login window (v1.0.50)

- **Ghost-tab reconciliation.** The tab registry in `logs/browser/tabs.json` can outlive the
  pages it describes (Chrome restart, page closed via CDP, crash). Those records kept counting
  against the per-candidate tab budget, so later runs aborted with
  `tab limit reached (limit_regular_per_candidate_N)`. `candidate_pool_runner._tidy_tabs` now compares
  every registry row with the live CDP target list and closes rows whose target is gone
  (`reason="ghost_target"`, `force=True`). Rows with `submission_pending` are never touched and the
  closed record keeps its URL and timestamps; the tidy result reports `ghosts`.
- **Human login window.** `scripts/ops/browser_ops.py launch <MK-ID> --login-window` opens the
  candidate's own Chrome (their port, their user-data directory) on the Google sign-in page so the
  person can repair the mailbox session by hand. Hard-block findings (`duplicate_port`,
  `user_data_symlink`, `cdp_owned_by_other_profile`, ...) still refuse the launch; only the
  "not authenticated yet" check is relaxed, and the registry task is set to `awaiting_human_login`.
