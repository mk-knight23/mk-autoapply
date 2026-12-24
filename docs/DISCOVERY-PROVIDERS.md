# Discovery Providers

All providers return the canonical `NormalizedJob` schema (`core/discovery/schema.py`) and run
without launching a browser unless explicitly noted.

| Provider | Default | Requires | Network | Cost | Status |
|---|---|---|---|---|---|
| `official_ats` | enabled | nothing | public board APIs | ₹0 | IMPLEMENTED, LOCALLY VERIFIED (mock fetcher) |
| `httpx` | enabled | httpx (installed) | public JSON feeds | ₹0 | IMPLEMENTED, LOCALLY VERIFIED (local HTTP server) |
| `scrapling` | enabled | scrapling parser | none (HTML supplied) | ₹0 | IMPLEMENTED, LOCALLY VERIFIED |
| `crawl4ai` | **disabled** | `MK_ENABLE_CRAWL4AI=1` | public pages | ₹0 | IMPLEMENTED (local dispatcher), LOCALLY VERIFIED |
| `firecrawl` | **disabled** | `MK_ENABLE_FIRECRAWL=1` + `FIRECRAWL_API_KEY` | hosted API | paid (tracked per call) | IMPLEMENTED, MOCK VERIFIED |
| `lightweight_browser` | **disabled until an engine is qualified** | promoted engine (see `docs/BROWSER-ENGINES.md`) + binary in `~/.mk-autoapply-eval/engines` | public pages via local engine | ₹0 | IMPLEMENTED, LOCALLY + LIVE-READ-ONLY VERIFIED (Lightpanda 1.0.10) |

## Selection (`core/discovery/manager.py`)

`kind` → preference order:

- `ats_boards` → `official_ats`, `httpx`
- `json_feed` → `httpx`
- `html_listing` → `scrapling`, `crawl4ai`, `lightweight_browser`
- `browser_listing` → `lightweight_browser`
- `site_map` → `firecrawl`

The manager records every selection in `logs/.../decisions.jsonl` when a `decision_log` is
configured. Unavailable providers are skipped with the reason recorded. Provider exceptions are
captured into `errors` (never crash the manager).

## Adaptive JS fallback (P2)

For `html_listing` requests the manager runs the browserless provider first and, when it yields
**0 jobs** (JS-rendered listing, selector miss, or provider exception), makes **one** fallback
attempt through `lightweight_browser` (qualified lightweight engine, e.g. Lightpanda) — never a
candidate Chrome, never an authenticated page. Decision-log fields:

- `selected_provider` (browserless, e.g. `scrapling`), `provider` (final, e.g. `lightweight_browser`)
- `fallback_from`, `fallback_reason` (`no_jobs_from_browserless` | `browserless_errors:…`)
- `fallback_provider`, `fallback_jobs`, optional `fallback_errors`
- `fallback_skipped` when not attempted (`disabled_by_request`, `no_url`, `benchmark_required`, …)

Disable per request with `extra={"js_fallback": False}`. Explicit `provider=` never falls back.

## Engine admission / concurrency (`lightweight_browser`)

- `ProviderRegistry(admission=...)` passes the shared resource-governor predicate into
  `LightweightBrowserProvider`; when it returns false the provider refuses to launch an engine
  (`errors=["discovery_throttled:governor"]`). Admission is checked *before* spawning the process.
- `max_concurrent` (default 2, env `MK_LIGHTWEIGHT_MAX_CONCURRENT`) bounds simultaneous engine
  processes; excess requests get `discovery_throttled:max_concurrent_reached`. Slots are always
  released in `finally` (engine crash included).

## Scrapling provider (`core/discovery/providers/scrapling_provider.py`)

- **Selector profiles** live in `core/discovery/selector_profiles.json` (versioned JSON:
  container selector, field selectors, required fields, fingerprint, failure diagnostics).
  `bump_version()` is the only way a selector changes; adaptive recovery never rewrites it.
- **JSON-LD** `JobPosting` blocks are extracted first (confidence 1.0).
- **Card extraction** via selector profile; confidence = `0.4 + 0.08 × present_fields`
  (title+url required, ≥ 0.5 to accept).
- **Adaptive recovery** when the container selector misses: Scrapling `relocate()` at 40/25/15%
  against the stored container snippet, unioned with a deterministic heading+link finder.
  Candidates must validate (title 2–160 chars, same-host URL), are flagged
  `raw_meta.adaptive=true, needs_review=true`, and are logged to the store diagnostics.
  Safe-guard: profiles whose name looks like an application/login form or whose fields are
  not listing fields are rejected (`_assert_discovery_only`) — adaptive relocation is never
  available for candidate fields, account selection or submit controls.
- **Legacy limitation observed**: changed tags/removed siblings can drop relocate similarity
  below threshold (33% in our fixture) — hence the validated fallback path.

## HTTPX provider

Public JSON feeds (`{"jobs": [...]}`, `[...]`, `results/items/data/postings/vacancies`).
SSRF guard rejects private/loopback/link-local hosts unless `allow_local=True` (tests only).
HTTP 429/503 → retryable `RateLimitError`; other 4xx → permanent failure.

## Optional providers

- **Crawl4AI** — enabled only via env; performs multi-page crawling through the local
  `AdaptiveDispatcher` (bounded concurrency, per-origin serialization, admission callback),
  never spawning its own browser pool.
- **Firecrawl** — `map_site(url)` → career URLs filtered by career/jobs keywords; rejects
  private URLs before any request; refuses payloads containing candidate keys
  (resume/cv/answers/cookie/token/password/profile/candidate); returns credits used and
  estimated cost.

## Shared catalog (`core/discovery/catalog.py`)

`ingest_jobs(registry, jobs, provider=...)` validates, hashes content, dedupes and writes to
the canonical `shared_jobs` table via `ingest_shared_jobs`, keeps a sidecar
`shared/catalog_meta.json` (content hashes + per-provider counters) and appends a provenance
record to `shared/discovery_runs.jsonl`. Provider-level stats: jobs seen/new/duplicate/changed/
invalid, last run time.

Verified live against the existing 1,224-row shared catalog: `mk doctor` reports
`shared_catalog 1224 active / 1224 total`.

## Daily routine wiring (dry-run first)

`core/discovery/routine_step.py` + CLI `scripts/ops/browserless_discovery.py`:

```
.venv/bin/python scripts/ops/browserless_discovery.py --max-boards 6            # dry-run smoke
.venv/bin/python scripts/ops/browserless_discovery.py --apply --json            # ingest shared catalog
.venv/bin/python scripts/ops/browserless_discovery.py --apply --distribute      # + distribute to un-stopped candidates
```

- Reads `ats_boards.{greenhouse,lever,ashby}` from the runtime `config.yaml`.
- Fetches **all titles** (`--titles all`, default) because the catalog serves every candidate's
  role family; per-candidate role/platform/country filtering stays in
  `matches_candidate_preferences` at distribution. `--titles ai` keeps the legacy AI filter.
- Providers get `ProviderRegistry(admission=governor_admission(ResourceGovernor()))`, so the
  dispatcher stops submitting new board requests whenever `allows_new_discovery()` is false.
- Dry-run unless `--apply`; `--distribute` requires `--apply`; STOP/PAUSE in the runtime root
  skips the pass entirely; JSON report written to `logs/discovery/browserless-<ts>.json` and a
  decision line to `logs/discovery/decisions.jsonl`.
- Hooked into `scripts/ops/routine.py` via `--browserless-discovery [--discovery-apply]
  [--discovery-distribute] [--discovery-max-boards N]` (logged as `browserless discovery: …`),
  and into `scripts/ops/maintenance_tick.py` via `--browserless-discovery
  [--browserless-apply] [--browserless-distribute] [--browserless-max-boards N]`. The Hermes
  daily maintenance wrapper now passes `--browserless-discovery` (dry-run) at 03:30 IST.

Live smoke (real public boards, dry-run, no browser):

| Run | Boards | Jobs | Errors | Elapsed | Governor |
|---|---|---|---|---|---|
| greenhouse (6 slugs, config.example.yaml) | 6 | 3,084 | 0 | 3.27 s | green |
| lever+ashby (4 slugs) | 4 | 601 + 1,214 | 0 | 3.04 s | green |

Report: `logs/discovery/browserless-20261224-193252.json` (dev run). In the live runtime the
same CLI returns `skipped: stop_file_present` while `~/.mk-autoapply-live/STOP` exists.

