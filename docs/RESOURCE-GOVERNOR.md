# Resource Governor

## Existing governor (v1.0.40, unchanged)

`core/orchestration/resources.py` — dependency-free sampler (macOS `sysctl`/`vm_stat`, Linux
`/proc/meminfo`, `os.getloadavg()`, `ps` RSS for MK AutoApply processes) with modes
`green → yellow → orange → red → recovery` and hysteresis. Supervisor admission:
green = full concurrency; yellow = apply −1, discovery −1; orange/red = no new workers;
recovery = gradual return after N stable samples.

Config keys in `core/orchestration/config.py`: `resource_guard`,
`resource_poll_interval_sec`, `automation_memory_soft_limit_mb`,
`automation_memory_hard_limit_mb`, `resource_recovery_stable_samples` (defaults 6000/8000 MB,
15 s poll). Configured concurrency on this host stays apply 3 / discovery 3.

## New: discovery admission via the governor

`core/discovery/dispatcher.py` accepts an `admission: Callable[[], bool]` callback. When it
returns false the dispatcher stops submitting new work (bounded in-flight work finishes),
increments `throttled_samples` and briefly backs off — this is how the browserless discovery
layer respects the global resource state without a second governor. `routine_step` passes
`governor_admission(governor)` into `ProviderRegistry(admission=...)`, which forwards it to the
dispatcher-based providers **and** the lightweight engine provider (P2).

## P4 — engine capacity, hygiene and recovery

- **`ResourceGovernor.engine_limit(base)`** — concurrent lightweight engine workers allowed per
  state: `green = base`, `yellow = base-1` (min 1), `orange = min(2, base//2)`,
  `red = 0`, `recovery = max(1, base//2)`. Wired end-to-end:
  `routine_step.governor_capacity(governor)` → `ProviderRegistry(capacity=...)` →
  `LightweightBrowserProvider(capacity=...)`; `effective_cap() = min(max_concurrent, capacity(max_concurrent))`.
  Zero capacity → `discovery_throttled:engine_capacity` (no engine spawned); admission still
  refuses launches in orange/red (`discovery_throttled:governor`). Legacy governors without
  `engine_limit` keep the static cap.
- **`core/orchestration/engine_hygiene.py`** — `inspect_engines(manager, idle_timeout_min)`
  reports managed engine processes (age, RSS, CDP health, idle-eligible) + orphan engine
  binaries; `cleanup_engines(apply=False)` is dry-run by default, and with `apply=True`
  gracefully shuts down managed engines older than `idle_timeout_min` (default 10 min — every
  provider request is short-lived, so anything older is leaked) and optionally terminates
  verified orphans (`kill_orphans=True`, only cmdlines under the engine directory with an
  engine binary name). Personal Chrome / candidate profiles are never touched.
- **`scripts/ops/maintenance_tick.py --engine-hygiene [--engine-idle-min N] [--apply]`** —
  runs the engine sweep and adds `report["engines"]`; summary line shows
  `engines=N orphans=N engine_shutdown=N`.
- **Supervisor startup recovery** — `Supervisor.run()` calls `_engine_startup_hygiene()`
  (read-only): prunes dead engine registry entries and logs orphan/idle engine processes at
  startup. It never terminates anything itself.
- Tests: `tests/test_parallel_hygiene.py` (12): `engine_limit` per state, zero-capacity block,
  capacity shrink/recover, capacity-error fallback, `governor_capacity` mapping and legacy
  governor handling, hygiene dry-run vs apply (only eligible), maintenance integration, and a
  real Lightpanda process shut down by `cleanup_engines(apply=True)` with verified exit.
- Remaining deferred from P4: multi-candidate concurrent supervisors (each candidate root still
  runs its own supervisor; host-level cap = 2 active Chrome candidates on this 16 GB machine),
  dashboard views for engine capacity/hygiene, and enabling engine hygiene in the daily cron
  (cron jobs remain paused by owner state).

Initial capacity settings for a 16 GB Mac (from the upgrade spec; not all exist in
`ExecutionConfig` yet — only the resource keys above are implemented):

```
active_browser_candidates: 2
experimental_browser_candidates: 3
discovery_workers: 4
maximum_discovery_workers: 8
application_tabs_per_candidate: 2
final_submissions_per_candidate: 1
idle_browser_timeout_minutes: 10
resource_poll_seconds: 15
browser_heartbeat_seconds: 30
browser_memory_warning_mb: 2500
automation_memory_soft_limit_mb: 6000
automation_memory_hard_limit_mb: 8000
```

## Dispatcher limits (browserless discovery)

- `max_concurrency` (default 4) — bounded thread pool;
- `per_origin_concurrency` (default 1) — one in-flight request per host;
- `per_origin_min_interval_sec` — optional pacing;
- `max_attempts` + exponential backoff (cap 8 s);
- `RateLimitError` → per-origin cooldown (`rate_limit_cooldown_sec`, or `retry_after`);
- cancellation event stops new work immediately;
- no nested browser pools (providers are browserless; Crawl4AI provider reuses this
  dispatcher rather than the library's crawler).

## Status

Existing governor: unchanged, previously IMPLEMENTED/LOCALLY VERIFIED.
New dispatcher admission/per-origin gates: IMPLEMENTED, LOCALLY VERIFIED (tests: bounded
concurrency, per-origin serialization, rate-limit cooldown, cancellation, throttle-until-allowed).
Supervisor wiring of `allows_new_discovery()` into the discovery manager: DONE via
`routine_step` (`governor_admission` + `governor_capacity` passed to `ProviderRegistry`).
P4 engine capacity / engine hygiene / supervisor startup recovery: IMPLEMENTED, LOCALLY VERIFIED
(`tests/test_parallel_hygiene.py`, full suite 634 tests OK).
