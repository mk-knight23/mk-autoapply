# MK AutoApply — Headless Browser Architecture Completion Report (2026-12-24)

Phases P0–P6 executed across six working passes on the dev repository
(`~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core`, version **1.0.41**, uncommitted) and
synced to the live runtime (`~/.mk-autoapply-live`, campaign **STOPPED** throughout).
Raw validation record: `docs/bench/final_validation.json` (`scripts/ops/final_validation.py`).

## 1. Executive summary

- Installed and benchmarked three lightweight engines (**Lightpanda 1.0.10**, **Obscura 0.2.9**,
  **Moli 1.1.35**) in an isolated tree outside both repos; all pass the 7-workload discovery
  fixture suite at **24–42 MB idle RSS vs 813 MB for headless Chrome** (19–33× lower).
- Wired them behind a capability-gated engine contract, centralized process manager
  (`BrowserProcessManager`), a `benchmark_required` qualification gate and a real discovery
  provider; **Lightpanda is promoted discovery-only**; application execution stays Playwright.
- Added adaptive JS discovery fallback + governor-driven engine capacity, classification-assisted
  label filling and verification-ledger wiring (both flags default **off**), engine lifecycle
  hygiene + supervisor startup recovery, and a **Browser Intelligence** dashboard tab.
- P6 validation (`docs/bench/final_validation.json`): unit **648 tests OK (25 skipped)**,
  integration 67, isolation 32, 4-worker load 32/32 for two engines, 30 s soak per engine
  (0 failures, RSS plateau, no orphans), SIGKILL crash detection + recovery, version parity,
  docs, privacy audit `exposed=false`.
- Nothing was committed, tagged or deployed; the live campaign was never started (0 automation
  processes, `STOP` intact, cron paused by owner state).

## 2. Actual current architecture

```
Discovery (browserless first)                        Applications (unchanged core)
official_ats → httpx → scrapling → crawl4ai          verified platform driver → Playwright
        │  (0 jobs / error)                                    (native or authorized CDP)
        └─► lightweight_browser provider              Persistent Chrome per candidate
             (qualified engine: Lightpanda)             + shared form filler
             governed admission + capacity              + MK_SEMANTIC_FILL=1 assist (off)
             managed subprocess + registry              + shared submit verifier
                                                        + MK_VERIFICATION_LEDGER=1 (off)
Operations
ResourceGovernor (green/yellow/orange/red/recovery) → supervisor caps + apply/discovery/engine limits
engine_hygiene (inspect/cleanup, maintenance_tick --engine-hygiene) + supervisor startup check
Dashboard: BrowserIntelSection via /api/overview (private console only)
```

## 3. Repositories researched (versions verified via GitHub API)

| Project | Version reviewed | License | Installed? |
|---|---|---|---|
| lightpanda-io/browser | v1.0.10 (2026-12-18) | AGPL-3.0 | yes (eval tree) |
| h4ckf0r0day/obscura | v0.2.9 (2026-12-10) | Apache-2.0 | yes (default render build, no stealth) |
| lexmount/moli | v1.1.35 (2026-12-23) | MIT/Apache-2.0 | yes |
| microsoft/playwright | 1.65.3 installed (1.66.1 upgrade deferred) | Apache-2.0 | existing |
| browserbase/stagehand | 4.5.0 (PyPI) | MIT | isolated venv only |
| browser-use, Skyvern, Steel, Browserless, cloud browsers, browser39 | — | — | **not installed** (no measured benefit; local-first) |
| Obscura stealth builds | — | — | **rejected** (policy: no stealth/fingerprint evasion) |

## 4. Engines — installed / tested / rejected

| Engine | Workloads (local fixtures) | Live read-only (public Greenhouse posting) | Verdict |
|---|---|---|---|
| Chrome headless baseline | 7/7 | n/a | unchanged production application engine |
| Lightpanda 1.0.10 | 7/7 | correct title + 16.0k chars text, 43 MB, 1.5–4.5 s | **PROMOTED — public discovery only** |
| Obscura 0.2.9 | 7/7 | correct title + 16.2k chars, 51 MB, 16.4 s | installed, `benchmark_required` |
| Moli 1.1.35 | 7/7 | correct title + 16.0k chars, 75 MB, 2.5 s | installed, `benchmark_required` |
| HTTPX (browserless) | 2/7 (static only) | n/a | existing browserless tier |

Rejected / excluded: stealth builds, Browser Use/Skyvern/Steel/Browserless/cloud browsers,
browser39 — not installed; no stealth/fingerprint or CAPTCHA-evasion functionality was added.

## 5. Dependency changes

- Core dev/live venv: **no new runtime dependencies** in this pass (`httpx 0.28.1`,
  `psutil 7.1.3`, `scrapling 0.5.4`, `playwright 1.65.3` already present).
- Isolated eval tree `~/.mk-autoapply-eval/` (477 MB): engine binaries + tarballs, `venvs/stagehand`
  (Stagehand 4.5.0, not imported by core), download scripts, run logs.
- Web: unchanged dependencies; `node_modules`/`dist` only in dev repo (live has sources only).

## 6. Files added / modified (dev repo, uncommitted; all synced to live unless noted)

| Phase | Added | Modified |
|---|---|---|
| P1 engines | `core/automation/engines/{__init__,base,process_manager,cdp_engine,lightpanda,obscura,moli,chrome}.py`, `core/automation/stagehand_assistant.py`, `core/discovery/providers/lightweight_browser.py`, `scripts/ops/{bench_engines,probe_engine_live,engine_admin}.py`, `tests/fixtures/engines/*`, `tests/test_browser_engines.py`, `tests/test_stagehand_assistant.py`, `docs/HEADLESS-ENGINE-BENCHMARKS.md`, `docs/bench/engine_bench.json` | `core/automation/{capabilities,registry,router}.py`, `core/discovery/providers/registry.py`, `core/diagnostics/doctor.py`, `docs/BROWSER-ENGINES.md`, `CHANGELOG.md` |
| P2 discovery | `tests/test_discovery_routing.py`, `docs/bench/discovery_bench_p2.json` | `core/discovery/manager.py`, `core/discovery/providers/{registry,lightweight_browser}.py`, `scripts/ops/bench_discovery.py`, `docs/DISCOVERY-PROVIDERS.md`, `docs/INTEGRATION-BENCHMARKS.md` |
| P3 app intelligence | `core/forms/assist.py`, `tests/fixtures/forms/labelless_form.html`, `tests/test_semantic_fill_assist.py`, `tests/test_verification_ledger_wiring.py` | `core/common/form_filler.py`, `core/forms/snapshot.py`, `core/common/lifecycle.py`, `docs/SEMANTIC-FORMS.md`, `docs/APPLICATION-VERIFICATION.md` |
| P4 parallelism | `core/orchestration/engine_hygiene.py`, `tests/test_parallel_hygiene.py` | `core/orchestration/{resources,supervisor}.py`, `core/discovery/{routine_step.py,providers/*}`, `scripts/ops/maintenance_tick.py`, `docs/RESOURCE-GOVERNOR.md` |
| P5 dashboard | `scripts/web/browser_intel_data.py`, `web/src/components/BrowserIntelSection.jsx`, `tests/test_browser_intel_data.py`, `docs/DASHBOARD-BROWSER-INTEL.md` | `scripts/web/build_web_data.py`, `web/src/App.jsx`, `web/dist/*` (dev only), `web/src/data/snapshot.json` |
| P6 validation | `scripts/ops/final_validation.py`, `tests/test_final_validation_helpers.py`, `docs/bench/final_validation.json`, this report | `VERSION` 1.0.40 → 1.0.41, `README.md`, `web/package.json`, `web/index.html`, `CHANGELOG.md` (`## [1.0.41] — 2026-12-24`) |

## 7. Benchmark results (local fixtures; `docs/bench/engine_bench.json`)

| Engine | Idle RSS | Peak RSS | Launch | Shutdown | 4-worker agg RSS | CPU s | Orphans |
|---|---:|---:|---:|---:|---:|---:|---:|
| Chrome headless | 813.5 MB | 977.4 MB | 0.44 s | 0.20 s | 2,815.6 MB (3w) | 2.29 | 0 |
| Lightpanda 1.0.10 | 30.2 MB | 44.0 MB | 0.18 s | 0.19 s | 161.7 MB | 0.47 | 0 |
| Obscura 0.2.9 | 24.5 MB | 45.5 MB | 0.17 s | 0.19 s | 134.1 MB | 0.46 | 0 |
| Moli 1.1.35 | 41.7 MB | 84.1 MB | 0.19 s | 0.19 s | 230.2 MB | 0.64 | 0 |

## 8. Before / after

| Metric | Before | After | Improvement | Evidence |
|---|---|---|---|---|
| Discovery engine memory (idle) | 813.5 MB (Chrome headless) | 30.2 MB (Lightpanda) | **27× lower** | engine_bench.json |
| Discovery worker memory | ~938.5 MB/worker (Chrome) | 40.4 MB/worker (Lightpanda) | **23× lower** | bench workers_4 |
| Dynamic job listing discovery | browserless 0 jobs (needs full browser) | browserless first; JS fallback via Lightpanda (4 jobs, 1.2 s, 1 launch) | static path stays 4 ms / 0 launches | discovery_bench_p2.json |
| Label-less form controls | skipped (`no label`) | resolved via classification assist when `MK_SEMANTIC_FILL=1` | 0 → filled in real-DOM fixture | test_semantic_fill_assist |
| Post-submit verification | CSV/evidence only | append-only ledger states when `MK_VERIFICATION_LEDGER=1` | review queue in dashboard | test_verification_ledger_wiring |
| Engine lifecycle | no cleanup path | idle-timeout/hygiene sweep + orphan detection + startup check | `maintenance_tick --engine-hygiene` | test_parallel_hygiene |

## 9. P6 final validation (measured — `docs/bench/final_validation.json`, final run
`2026-12-24T21:07:39+0530`, harness `ok=true`)

| Check | Result |
|---|---|
| Unit suite (full) | **648 tests OK**, 25 skipped, 49.9 s |
| Integration modules (P1–P5) | 67 tests OK, 17.0 s |
| Isolation suites (candidate matrix, ownership fail-closed, non-owner safety, portal isolation) | 32 tests OK |
| Load: 4 workers × 8 loads | Lightpanda 32/32 ok, 162.2 MB agg (40.5/worker) in 3.06 s; Moli 32/32 ok, 248.9 MB agg (62.2/worker) in 2.69 s; 0 errors |
| Soak Lightpanda 30 s | 128 iterations (incl. page create/destroy cycles), **0 failures**, RSS 33.6 → 41.0 MB (peak 42.5, plateau), graceful shutdown, no orphan |
| Soak Moli 30 s | 123 iterations, **0 failures**, RSS 44.6 → 61.3 MB (plateau), graceful shutdown, no orphan |
| Failure recovery | SIGKILL detected, dead PID gone, registry pruned, fresh engine served fixture 6/6 cards |
| Version parity | `version OK: 1.0.41` |
| Privacy | `exposed=false`, tracked sensitive 0, history sensitive 0, 0 non-example e-mails in deliverables |
| Docs | all 10 expected deliverables present |

## 10. Status labels

- **IMPLEMENTED + LOCALLY VERIFIED**: engine layer/process manager, qualification gate, provider,
  adaptive fallback, assist fill, ledger wiring, engine capacity/hygiene, dashboard payload/UI,
  validation harness.
- **BENCHMARK VERIFIED**: 7-workload fixture suite for 4 browser engines + HTTPX; worker scaling;
  load/soak measurements above.
- **LIVE READ-ONLY VERIFIED**: public Greenhouse job posting loaded by Lightpanda/Obscura/Moli.
- **DISABLED / DEFAULT-OFF**: `MK_SEMANTIC_FILL`, `MK_VERIFICATION_LEDGER`, `MK_SEMANTIC_FORMS`
  (audit), Stagehand assistant, Obscura/Moli routing (`benchmark_required`).
- **DEFERRED / BLOCKED**: live campaign activation (STOPPED — owner decision), Playwright 1.66.1
  upgrade, form/upload/auth capabilities on lightweight engines (unverified → hard `False`),
  multi-candidate concurrent supervisors, long soak (1 h+), screenshots/visual benchmark,
  enabling hygiene/flags in cron (paused), commit/tag/push/deploy (owner review).

## 11. Rollback procedure

1. `engine_admin.py demote lightpanda` → router back to browserless + Playwright only
   (or delete `~/.mk-autoapply-eval/state/qualification.json`).
2. Unset the optional flags (`MK_SEMANTIC_FILL`, `MK_VERIFICATION_LEDGER`, `MK_SEMANTIC_FORMS`)
   → behaviour identical to the pre-pass filler/verifier code paths.
3. Engine binaries live outside the repos (`~/.mk-autoapply-eval`); removing that directory
   disables every lightweight path (probes report `binary_not_installed`).
4. Dev repo: all changes are uncommitted — `git checkout -- <file>` + remove untracked files
   returns to `HEAD 85ab1a6` (version 1.0.40). Live runtime keeps the pre-pass files in its own
   `backups/`/`STOP` flow; supervisor changes require a fresh STOP handoff to load.

## 12. Recommended next release

**v1.0.41 — Headless Engine & Discovery Intelligence** (version already bumped; CHANGELOG section
`## [1.0.41] — 2026-12-24` written; snapshot + web bundle rebuilt; version parity green).
Not committed, tagged, deployed or released — awaiting owner review per `docs/RELEASE_PROCESS.md`.
