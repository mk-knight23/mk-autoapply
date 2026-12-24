# Scaling Notes (multi-candidate, 16 GB macOS host)

## What this pass adds to the existing scaling model

Before: discovery required Chrome/Playwright per portal; every candidate would repeat the
same ATS board fetches; the supervisor's 3+3 worker caps were the only limit.

After (implemented, locally verified):

- **Browserless public discovery** — official ATS JSON, httpx feeds and Scrapling HTML
  parsing run at ~53 MB RSS and ~0.55 ms/page, so discovery no longer competes with browser
  memory (audit: one active candidate Chrome ≈ 1.8–2.4 GB, idle ≈ 0.9 GB).
- **Shared catalog** — one fetch → validated/deduped/hashed ingest into `shared_jobs` →
  existing deterministic per-candidate distribution. 10 candidates over 16 boards: 160 → 16
  requests (90% reduction, arithmetic model; 1,224 jobs already catalogued).
- **Bounded adaptive dispatching** — concurrency cap, per-origin serialization, retry budget,
  rate-limit cooldown, cancellation, governor admission hook.
- **Routing** — cheapest reliable engine per task with recorded reasons; refuses engine
  switches on restrictions or after submit intent.

## Target operating profile (unchanged constraints)

- max 2 active candidate Chromes concurrently (16 GB host); 3rd only experimentally;
- discovery: 4 workers (cap 8) browserless, gated by the resource governor;
- candidate registration scales (50+ rows in registry) independently of execution
  concurrency — registered candidates do not need a running browser;
- per-candidate isolation unchanged (own profile, answers, ledger, CDP port, STOP file).

## Not done yet (explicitly deferred)

1. ~~Wire `DiscoveryManager` into `routine.py` / supervisor~~ — **done** (`routine.py
   --browserless-discovery`, `maintenance_tick.py --browserless-discovery`, Hermes daily wrapper
   dry-run; see `docs/DISCOVERY-PROVIDERS.md`). Still deferred: turning on `--browserless-apply`
   / `--browserless-distribute` in the daily cron and passing shared jobs into the supervisor's
   apply queues automatically beyond the existing `distribute_shared_jobs` path.
2. ~~Pass `ResourceGovernor.allows_new_discovery()` into the dispatcher admission hook~~ —
   **done** for discovery providers (`ProviderRegistry(admission=governor_admission(gov))`).
   Remaining: the supervisor's own discovery workers still use its process-level gating.
3. ~~Wire semantic snapshots into `form_filler` behind a flag~~ — **done** (`MK_SEMANTIC_FORMS=1`
   audit wrapper in `fill_form_fields`; real-DOM fixture + live Greenhouse snapshot validated;
   see `docs/SEMANTIC-FORMS.md`). Remaining: use snapshot classification to drive filling and
   validate on one authorized live application (needs an un-stopped candidate).
4. Wire the verification ledger into the submit paths (intent before click; no auto-retry).
5. Enable candidate schedules / activation (blocked on consent, STOP, unverified salary &
   notice data — owner/candidate decisions, not code).
6. Playwright 1.66.1 upgrade and live 2-vs-3-candidate browser concurrency benchmark.
7. Owner MK-0001 migration into the unified registry; public Git history containment.
