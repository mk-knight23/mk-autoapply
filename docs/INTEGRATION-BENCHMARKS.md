# Integration Benchmarks (local synthetic fixtures, 2026-12-24)

Tool: `scripts/ops/bench_discovery.py` (rerunnable). Raw output:
`~/Downloads/MK-Hermes/discovery_bench_2026-12-24.json`.
Host: macOS 27.3.1, Python 3.12.16, synthetic fixtures served from a local 127.0.0.1 HTTP
server. **No browser was launched and no third-party site was contacted** in any benchmark.

## Discovery parsing (Scrapling selector-profile, in memory)

| Metric | Value |
|---|---|
| Fixture | `tests/fixtures/discovery/board_v1.html` (2 jobs/card page) |
| Pages per run × repeats | 100 × 5 = 500 page parses |
| Jobs extracted | 2 per page, 0 errors |
| p50 per page | **0.55 ms** |
| p95 per page | 0.54 ms |
| Throughput | ~1,499 pages/sec |
| Process RSS before → after / peak | 54.2 → 53.0 / **53.0 MB** |
| Pure-regex reference (count only) | 0.006 ms/page (not equivalent extraction) |
| Browser launches | **0** |

Context from the audit: an idle candidate Chrome was ~931 MB RSS / 10 processes.
The parser process is ~53 MB with no Chrome.

## HTTP fetch (httpx, local server)

| Metric | Value |
|---|---|
| Requests | 20 (JSON feed, 2 jobs each) |
| p50 | **6.0 ms** |
| p95 | 10.2 ms |

## Adaptive dispatcher scaling (16 local board URLs)

| Concurrency | p50 | p95 | max in-flight | Success |
|---|---|---|---|---|
| 1 | 0.086 s | 0.121 s | 1 | 16/16 |
| 4 | **0.038 s** | 0.038 s | 4 | 16/16 |

Bounded concurrency gives ~2.3× on 16 tiny local requests while never exceeding 4 in-flight.

## Shared catalog request model (arithmetic, not a live crawl)

16 boards × 10 candidates: per-candidate discovery = 160 requests; one shared refresh = 16
requests → **90% fewer requests**, 0 browser launches in either case. The 1,224-row catalog
was verified present in `~/mk-autoapply-data/registry.sqlite` by `mk doctor`.

## Test suite evidence

`cd ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core && .venv/bin/python -m unittest discover -s tests`
→ **Ran 552 tests in 29.3 s — OK (skipped=24)** (baseline before this pass: 506 tests).

New test files (46 tests): `test_discovery_providers.py` (20), `test_automation_router.py`
(8), `test_semantic_forms.py` (5), `test_verification_ledger.py` (7), `test_doctor.py` (6).

## P2 pass — adaptive engine routing (2026-12-24, measured)

`scripts/ops/bench_discovery.py` now also benchmarks the adaptive JS fallback
(`adaptive_routing` section; raw output `docs/bench/discovery_bench_p2.json`, same local
fixtures + 127.0.0.1 server):

| Fixture | Browserless (`scrapling`) | Fallback | Jobs | p50 per discover | Engine launches |
|---|---|---|---:|---:|---:|
| `static_board.html` (static listing) | 6 jobs extracted | not used | 6 | **0.004 s** | **0** |
| `dynamic_hydrate.html` (JS hydration) | 0 jobs (selector miss) | `lightweight_browser` (Lightpanda 1.0.10) | 4 | 1.215 s (cold engine launch + CDP + hydrate wait) | 1 |

The browserless path stays the default and pays no engine-launch cost; the engine is only
spawned for pages browserless extraction cannot read. Re-run:
`.venv/bin/python scripts/ops/bench_discovery.py --pages 100 --repeats 3 --out docs/bench/discovery_bench_p2.json`.

## Honest scope

- Measured: parse speed/memory, local HTTP fetch latency, dispatcher scaling, test suite,
  live read-only diagnostics.
- Modelled only: 10-candidate request reduction (arithmetic from the shared-catalog design).
- Not measured here: real internet discovery against Greenhouse/Lever/Ashby boards, live
  Playwright vs CDP throughput, 3-candidate browser concurrency, Firecrawl/Crawl4AI quality.
  Those require a live window with the owner and candidate consent.
