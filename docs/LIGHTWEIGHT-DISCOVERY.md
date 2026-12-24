# Lightweight Discovery (V1.0.43)

Goal of this pass: lightweight engines must do **actual campaign discovery work**, not only
pass standalone benchmarks.

## What was wired

1. `core/discovery/browser_fallback.py` — browser-backed fallback for public discovery:
   * empty official-ATS boards (API returned 0 jobs or failed) → public board URL
     (`boards.greenhouse.io/<slug>`, `jobs.lever.co/<slug>`, `jobs.ashbyhq.com/<slug>`);
   * `ats_boards.career_pages` in the campaign config (public JS career pages: `url`,
     optional `company`);
   * each target: plain HTTP fetch (`_static_fetch`) → `DiscoveryManager` `html_listing`
     request (Scrapling static extraction) → only on zero jobs/error, the qualified
     `lightweight_browser` provider (Lightpanda by default, `MK_LIGHTWEIGHT_ENGINE` to pick
     obscura/moli).
2. `core/discovery/routine_step.py::run_browserless_discovery` — after the ATS-API pass it
   runs the fallback (enabled by default; `browser_fallback=False` or
   `MK_DISCOVERY_BROWSER_FALLBACK=0` disables it), merges fallback jobs into the result and
   reports `browser_fallback: {requests_attempted, jobs_added, engines_used, requests[]}`.
3. `core/discovery/providers/lightweight_browser.py` — now uses generic extraction
   (`GENERIC_LISTING_JS`) when the fixture card selector finds nothing, records real execution
   metrics (`core/automation/engine_metrics.py`) and `stats.launches=1`.
4. `core/discovery/providers/official_ats.py` — records `stats.board_counts` and
   `stats.empty_boards` so the routine knows which boards need the browser fallback.
5. Mode gate — fallback is skipped when the operating mode forbids the lightweight family
   (`chrome_only`, `chromium_free`), recorded as `browser_fallback.skipped`.
6. No full browser and no Google Chrome are ever launched by this path; the engine process is
   shut down after each request by the provider.

## Read-only public verification (2026-12-24)

`.venv/bin/python scripts/ops/bench_discovery_routing.py --out docs/bench/discovery_routing.json`
(dry-run, temp state root, real network):

* `official_ats`: 2 public boards → **925 jobs**, 0 errors;
* career page `https://boards.greenhouse.io/anthropic`: Scrapling static extraction failed
  (`RetryableError: listing extraction failed`) → **Lightpanda** rendered it → **49 job links**
  extracted in ~2.0 s, merged into the run (jobs_added=49);
* engine metrics: lightpanda tasks=1 successful=1 fallbacks=1, p50 ~2.0 s.

Routing table (from the same artifact):

| Engine | Requests | Successful | Failed | Fallbacks |
|---|---|---|---|---|
| official_ats | 2 | 1 board group | 0 | 0 |
| lightweight_browser (lightpanda) | 1 | 1 | 0 | 1 |

## Production routine wiring notes

* Discovery crons remain **paused**; live campaign STOPPED. The wiring is in the code and is
  exercised by tests + the controlled dry-run above.
* To give the live routine public JS career pages, add under `ats_boards:` in the campaign
  config:

  ```yaml
  ats_boards:
    career_pages:
      - url: https://boards.example.com/careers
        company: Example
  ```

* `MK_LIGHTWEIGHT_ENGINE=obscura|moli|lightpanda` selects which qualified engine serves the
  fallback; concurrency/admission stay governed by `ResourceGovernor` (see
  `core/discovery/routine_step.py::governor_admission/governor_capacity`).

## Tests

`tests/test_lightweight_discovery_activation.py` — 9 tests: fallback request building, mode
block, board cap, career-page config parsing, routine wiring (unit, stubbed manager) and a live
fixture test where the **real production routine** falls back from Scrapling to a real
Lightpanda process against a local JS-rendered page, merges jobs, writes the decision log and
records metrics.
