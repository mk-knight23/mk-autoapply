# Resource Management, Browser Hygiene & Data-Root Maintenance

This document covers the resource-aware execution and maintenance capabilities added in
v1.0.40. All tools are stdlib-first (`ps`, `vm_stat`, `sysctl`, SQLite, urllib) so they run on
the existing local Mac without new dependencies.

## 1. Adaptive resource governor (`core/orchestration/resources.py`)

The supervisor samples host memory, load average and the RSS of MK AutoApply processes and
maps them to five modes with hysteresis:

| Mode | Trigger (defaults) | Admission behaviour |
|---|---|---|
| `green` | available memory > 20%, automation RSS < 4800 MB, load/core < 1.5 | full concurrency |
| `yellow` | available memory ≤ 20%, automation RSS ≥ 4800 MB, or load/core ≥ 1.5 | apply concurrency reduced by 1, discovery reduced by 1 |
| `orange` | available memory ≤ 10%, automation RSS ≥ 6000 MB, or load/core ≥ 2.5 | **no new** apply or discovery workers; in-flight work finishes |
| `red` | available memory ≤ 5%, or automation RSS ≥ 8000 MB | **no new work**; supervisors drain |
| `recovery` | returning from orange/red | held for 3 consecutive healthy samples, then green |

When a mode drops, running workers are never killed mid-submission; only admission of new
workers is restricted. `supervisor.snapshot()` exposes `resources.state` and the last snapshot.

Configuration (in `config.yaml` → `execution:` or `campaign_parallel.yaml` → `execution:`):

```yaml
execution:
  resource_guard: true
  resource_poll_interval_sec: 15
  automation_memory_soft_limit_mb: 6000
  automation_memory_hard_limit_mb: 8000
  resource_recovery_stable_samples: 3
```

Diagnostic:

```bash
.venv/bin/python scripts/ops/resources.py
```

## 2. Managed browser hygiene (`core/orchestration/browser_hygiene.py`)

- Discovers only Chrome main processes whose `--user-data-dir` belongs to MK AutoApply
  (`~/.mk-autoapply-live/user_data` or any `candidates/<MK-XXXX>/browser_data[/chrome]`).
  Personal Chrome instances are never touched.
- Reports candidate, PID, CDP port, tab count, runner activity and process-tree RSS.
- Closes only **verified idle** managed browsers: 0 open pages AND no active runner command
  for that candidate/workspace. Only the main PID is signalled (`SIGTERM`).

```bash
.venv/bin/python scripts/ops/browser_hygiene.py            # inspect (dry-run)
.venv/bin/python scripts/ops/browser_hygiene.py --apply    # close verified idle browsers
```

## 3. Cleanup (`scripts/ops/cleanup.py`)

Existing repo-cache/claim/log cleanup was extended with:

- `--data-root <path>` (repeatable): inspect candidate data roots.
- `--browser-cache`: prune only allow-listed disposable Chrome cache dirs for **closed**
  managed profiles (`Default/Cache`, `Default/Code Cache`, `Default/GPUCache`,
  `Default/ShaderCache`, `GrShaderCache`, `ShaderCache`, Dawn caches). **Never** touches
  `Cookies`, `Login Data`, `Local State`, `Local Storage`, `IndexedDB`, `Session Storage`,
  `Preferences` or `Service Worker`. Profiles with a running Chrome main process are skipped.
  Symlink targets escaping the profile directory are ignored.
- `--keep-backups-days N` (default 7): delete old `*.bak-*` files inside workspaces/data roots
  (skips `backups/`, `logs/`, `evidence/`, `browser_data`).

Recommended commands:

```bash
# Daily deep cleanup (dry-run first, then --apply)
.venv/bin/python scripts/ops/cleanup.py --dry-run --browser-cache --data-root ~/mk-autoapply-data
.venv/bin/python scripts/ops/cleanup.py --apply --browser-cache --data-root ~/mk-autoapply-data

# Combined maintenance tick (idle browsers + cleanup + JSON report under logs/maintenance/)
.venv/bin/python scripts/ops/maintenance_tick.py --apply --browser-cache --close-idle --data-root ~/mk-autoapply-data
```

Scheduled Hermes cron jobs (no agent, local delivery):

- `mk-browser-hygiene-hourly` (every 60m): close verified idle managed browsers + cheap cleanup.
- `mk-maintenance-daily` (03:30 Asia/Kolkata): full cleanup incl. closed-profile browser caches.

## 4. Candidate data-root migration (`scripts/ops/migrate_roots.py`)

Consolidates a candidate workspace + registry row/events/schedule from a stray root into the
canonical root (`~/mk-autoapply-data`). Dry-run default; originals are never deleted or modified.

```bash
# inspect plan (refuses if Chrome is running on the source profile)
.venv/bin/python scripts/ops/migrate_roots.py --candidate MK-0002

# apply: copies workspace, rewrites absolute paths, merges registry, writes manifest + target registry backup
.venv/bin/python scripts/ops/migrate_roots.py --candidate MK-0002 --apply

# verify / rollback
.venv/bin/python scripts/ops/migrate_roots.py --verify ~/mk-autoapply-data/system/migrations/<ts>/manifest.json
.venv/bin/python scripts/ops/migrate_roots.py --rollback ~/mk-autoapply-data/system/migrations/<ts>/manifest.json
```

Safety: refuses cross-profile copy while Chrome is running; idempotent; backups via SQLite
online backup API; preserves STOP/paused state; source preserved for rollback/audit.

## 5. Current physical limits (16 GB Mac)

- One candidate Chrome: ~0.6–0.9 GB RSS idle (10 procs), ~2.4 GB at 3 tabs.
- Safe concurrent browser candidates: **2** (≈4–5 GB); 3 is tight; more → memory pressure.
- Registered candidates are unlimited (workspace + registry row ≈ <1 MB each + on-demand browser profile).
