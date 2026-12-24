# MK AutoApply V1.0.43 — Multi-Engine Browser Architecture: Completion Report

Date: 2026-12-24 (IST) · Baseline HEAD: `cae3a02` (v1.0.42) · Proposed version: **1.0.43** (local only,
uncommitted, not tagged/pushed) · Scope: MK-0001 development repository
(`~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core`). Live runtime **not modified**.

## 1. Starting state (verified before work)

* Live `~/.mk-autoapply-live`: `STOP` present, `PAUSE` absent, 0 automation/supervisor processes,
  CDP 9222 closed, 0 Chrome processes with `--user-data-dir=.../mk-autoapply-live/user_data`,
  worker flag `logs/orchestrator/workers/indeed-discovery.pause` present, `VERSION` 1.0.42.
  Cron jobs remain paused (untouched).
* Dev baseline test suite: **680 tests OK (26 skipped)** (`unittest discover -s tests`).

## 2. Root causes found

| Gap | Cause |
|---|---|
| Lightpanda processed 0 campaign discovery tasks | `run_browserless_discovery` only issued `ats_boards` (official API) requests; the JS fallback only fired for `html_listing` requests nobody made; the lightweight provider's extraction was fixture-card-only (`.job-card`) so real board pages yielded 0 jobs |
| Obscura/Moli installed but never routed | qualification gate stayed `benchmark_required`; no qualification state model, no operator control |
| Engine enable/disable/operating modes missing | no config layer between registry and router |
| Driver tabs invisible to TabManager | 9 direct `new_page()`/popup sites bypassed admission/registration |
| Submission tabs not protected | `mark_submission_pending`/`mark_protected` existed but no call site used them |
| Fail-open tab behavior | `admit_new_tab` returned `(True, "fail_open")` on registry error; `_load` silently reset a corrupt registry; `release_tab(close=True)`/`close_tab` could close protected tabs |
| Chrome was structurally mandatory | `ensure_chrome_open` had no mode gate; no permission concept for family/mode |
| No Chrome-independence visibility | no operation matrix, no measured counts, dashboard had no engine controls |

## 3. Implemented

**Operating modes & engine control** — `core/automation/browser_config.py` (8 modes, family restrictions,
per-engine `enabled`/`scope`, preferences, validated load, rollback snapshots, env overrides);
`scripts/ops/browser_modes.py`; dashboard `POST /api/browser/*` + `GET /api/browser/routes` + Engine
Management panel (`web/src/components/EngineManagementSection.jsx`).

**Qualification** — 11-state model in `registry.py`; scope gates in `browser_config.engine_permitted`;
`engine_admin.py list/promote --scope/demote`; evidence in `~/.mk-autoapply-eval/state/qualification.json`
and `docs/bench/engine_verification.json`.

**Routing** — `AutomationRouter` now enforces mode/family/scope/preferences/candidate permissions,
reports `NO_COMPATIBLE_ENGINE` with `missing_capability` + `recommended_action`.

**Lightweight discovery activation (P0)** — `core/discovery/browser_fallback.py` wired into
`routine_step.run_browserless_discovery` (empty boards + `ats_boards.career_pages`):
static fetch → Scrapling → Lightpanda/Obscura/Moli; generic extraction (`GENERIC_LISTING_JS`);
`official_ats` empty-board stats; metrics recording; `mk-tab`/mode gates.

**Tab lifecycle (P0)** — `core/common/tab_registration.py`; all 9 driver tab sites registered;
submission protection wired through `core/common/lifecycle.py` (all 14 baseline call sites) plus
driver wrappers for mygreenhouse/ashby/indeed/generic; TabManager fails safe (admission refused on
registry error/corruption), preserves corrupted registries with `repair`, atomic `reserve_tab`,
parent-child popup protection, dead-owner lease fencing, protected tabs unclosable.

**Independent full browsers (P1)** — `core/automation/engines/playwright_browsers.py` (Firefox, WebKit,
bundled Chromium) on isolated profiles under `~/.mk-autoapply-eval/browsers`; Playwright Firefox/WebKit/
Chromium checks in registry + router. Chrome launches are refused when the mode forbids Chrome.

## 4. Evidence (measured, this host)

### ENGINE COMPARISON (`docs/bench/engine_comparison.json`)

| Engine | RAM (idle/peak) | CPU s (7 workloads) | Speed (launch) | Accuracy (fixtures) | Qualification |
|---|---|---|---|---|---|
| lightpanda 1.0.10 | 30.2 / 44.0 MB | 0.47 | 0.18 s | 7/7 | DISCOVERY_ONLY (promoted) |
| obscura 0.2.9 | 24.6 / 45.5 MB | 0.50 | 0.03 s | 7/7 | DISCOVERY_ONLY (promoted) |
| moli 1.1.35 | 41.7 / 84.5 MB | 0.57 | 0.14 s | 7/7 | DISCOVERY_ONLY (promoted) |
| webkit (Playwright) | 213.8 / 251.8 MB | 0.94 | 6.97 s | 7/7 | DISCOVERY_ONLY (promoted) |
| playwright_chromium | 270.7 / 432.5 MB | 1.48 | 2.58 s | 7/7 | DISCOVERY_ONLY (promoted) |
| chrome_headless (isolated) | 813.5 / 977.4 MB | 2.29 | 0.44 s | 7/7 | benchmark baseline only |
| firefox (Playwright 159.0) | — | — | — | launch blocked | BENCHMARK_REQUIRED (NOT promoted) |
| httpx | — | — | — | 2/7 (static, by design) | discovery (browserless) |

4-worker aggregate RSS: lightpanda 161.7 MB · obscura 134.5 MB · moli 230.4 MB · webkit 2843 MB ·
playwright_chromium 4696 MB (Chrome baseline 3 workers ≈ 2.8 GB in earlier run).

### WORKFLOW COMPATIBILITY

| Workflow | Chrome | Lightpanda | Obscura | Moli | Firefox | WebKit |
|---|---|---|---|---|---|---|
| public discovery | ✓ | ✓ | ✓ | ✓ | ✗ blocked | ✓ |
| JS rendering | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ |
| screenshot | ✓ | ✗ no capability | q | q | ✗ | q |
| form inspection / upload / dynamic questions / auth / submission | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |

### DISCOVERY ROUTING (`docs/bench/discovery_routing.json`, read-only real public data)

| Engine | Requests | Successful | Failed | Fallbacks |
|---|---|---|---|---|
| official_ats (2 Greenhouse boards) | 2 | 2 boards → 925 jobs | 0 | 0 |
| lightweight_browser (lightpanda) on `boards.greenhouse.io/anthropic` | 1 | 1 (49 job links, ~2.0 s) | 0 | 1 |

### CHROME INDEPENDENCE (`docs/CHROME-INDEPENDENCE.md`, `docs/bench/chrome_independence.json`)

| Operation | Chrome Required | Alternative | Verified |
|---|---|---|---|
| public_job_discovery | no | official_ats/httpx + lightpanda/obscura/moli/webkit/playwright_chromium | yes (read-only public) |
| ats_board_discovery | no | official_ats (browserless) | yes |
| job_description_extraction | no | httpx | yes |
| javascript_rendering | no | lightpanda (fixtures 7/7), obscura/moli/webkit/playwright_chromium | yes |
| career_page_resolution | no | scrapling static + lightweight fallback | no (static misses JS pages) |
| screenshot_generation | no | obscura/moli/webkit/playwright_chromium (capability declared) | no (not asserted) |
| application_form_inspection | yes | none qualified | no |
| document_upload | yes | none | no |
| dynamic_question_completion | yes | none | no |
| authenticated_workflow | yes | none (candidate sessions live in Chrome CDP) | no |
| application_preparation | yes | none | no |
| final_submission | yes | none | no |
| confirmation_verification | yes | none | no |

Counts: 13 operations, 7 Chrome-required, 7 Chromium-required, 4 verified. Measured tasks: 1 discovery
task (Lightpanda) → Chrome-free 100 % / Chromium-free 100 % on that measured sample only; application
workloads remain Chrome. The 7 Chrome-required rows are the legacy Chrome-based application drivers kept
from the previous version (no Chrome-free equivalent qualified yet): form inspection, document upload,
dynamic question completion, authenticated workflow, application preparation, final submission,
confirmation verification.

### RESOURCE COMPARISON

| Metric | Before | After | Improvement |
|---|---|---|---|
| Qualified discovery browser engines | 1 (lightpanda) | 5 (lightpanda, obscura, moli, webkit, playwright_chromium) | 5× alternatives |
| Lightweight engines doing real campaign discovery | 0 tasks | Lightpanda: 49 jobs from a real public JS board (~2.0 s, 1 launch) | P0 closed |
| Idle RSS per discovery engine | Chrome 813 MB | Lightpanda 30 MB (3.7 %), obscura 24.6 MB (3.0 %), moli 41.7 MB (5.1 %) | 95–97 % less |
| Driver tabs registered by TabManager | 0 of 9 sites | 9 of 9 + popup adoption | 9 |
| Submission paths protecting their tab | 0 | 14 baseline call sites + 4 driver wrappers | all |
| Fail-open tab paths | admission + corrupt registry + close guards | fail-safe (admission refused, registry preserved, protected tabs unclosable) | 3 |
| Browser modes / engine controls | none | 8 modes + per-engine enable/disable + family toggles + rollback | new |

## 5. Tests & gates

* Unit suite: **738 OK (25 skipped)** — baseline 680 (26 skipped); +58 tests in
  `test_browser_operating_modes` (21), `test_tab_lifecycle_p0` (18),
  `test_lightweight_discovery_activation` (9), `test_chrome_disabled_acceptance` (10).
* Frontend: `npm run lint` clean; `VITE_BASE=/mk-autoapply/ npm run build` OK (dist rebuilt).
* `version_sync.py --check` OK (1.0.43); privacy audit `any_exposure: false`.
* Chrome-disabled acceptance (10 tests): chromium_free blocks every Chromium-family engine,
  `ensure_chrome_open`/`get_context` refuse to launch Chrome, router returns `NO_COMPATIBLE_ENGINE`
  for application work, invalid config rolls back, process count unchanged (pgrep before/after).
* Chromium-free: `chromium_free` also blocks unverifiable-family engines (selenium, agent_browser,
  browser_skill); browserless + lightweight + WebKit stay permitted.

Status legend: IMPLEMENTED (code+tests) · FIXTURE VERIFIED · READ-ONLY VERIFIED · BENCHMARK VERIFIED ·
QUALIFIED · EXPERIMENTAL · NOT TESTED · BLOCKED · DISABLED.

* Discovery routing activation: IMPLEMENTED, FIXTURE VERIFIED, READ-ONLY VERIFIED (real public board).
* Obscura / Moli / WebKit / playwright_chromium: BENCHMARK VERIFIED (7/7), READ-ONLY VERIFIED
  (probes), QUALIFIED (discovery_only).
* Firefox: installed, launch BLOCKED on this host — NOT qualified.
* Operating modes, engine controls, rollback: IMPLEMENTED, unit-verified.
* Tab registration/protection/fail-safe: IMPLEMENTED, unit-verified (no live campaign run by design).
* Application/submission on non-Chrome engines: NOT TESTED / NOT QUALIFIED (policy).
* Stagehand: unchanged (isolated eval only, disabled) — NOT TESTED in this pass.
* Semantic fill / verification ledger: unchanged default-off flags; existing tests still pass.
* Dashboard engine management: IMPLEMENTED, lint/build OK; not visually regression-tested in a browser.

## 6. Files modified / added

Modified (36): `CHANGELOG.md`, `README.md`, `VERSION`, `core/automation/{capabilities,registry,router}.py`,
`core/automation/engines/{__init__,base}.py`, `core/browser/tab_manager.py`, `core/common/{browser,lifecycle}.py`,
`core/direct/generic.py`, `core/discovery/{routine_step,providers/lightweight_browser,providers/official_ats}.py`,
`core/platforms/{ats/ashby,builtin/driver,indeed/driver,mygreenhouse/driver,portal_handoff,ziprecruiter/driver}.py`,
`core/runner/workers.py`, `scripts/run.py`, `scripts/ops/{bench_engines,browser_manager,engine_admin,probe_engine_live}.py`,
`scripts/web/{browser_intel_data,web_server}.py`, `tests/{__init__,test_browser_engines}.py`,
`web/{index.html,package.json}`, `web/src/{App.jsx,components/BrowserIntelSection.jsx,data/snapshot.json}`.

Added (34): `core/automation/{browser_config,engine_inventory,engine_metrics}.py`,
`core/automation/engines/playwright_browsers.py`, `core/common/tab_registration.py`,
`core/diagnostics/chrome_independence.py`, `core/discovery/browser_fallback.py`;
scripts `bench_compare.py`, `bench_discovery_routing.py`, `browser_modes.py`, `sync_plan.py`;
tests (4 files: `test_browser_operating_modes.py`, `test_tab_lifecycle_p0.py`,
`test_lightweight_discovery_activation.py`, `test_chrome_disabled_acceptance.py`);
docs (10: `BROWSER-ENGINE-ARCHITECTURE`, `BROWSER-OPERATING-MODES`, `ENGINE-COMPATIBILITY-MATRIX`,
`ENGINE-QUALIFICATION`, `LIGHTWEIGHT-DISCOVERY`, `TAB-LIFECYCLE`, `BROWSER-ROLLBACK`,
`CHROME-INDEPENDENCE`, `SYNC-PLAN`, this completion report);
`docs/bench/{engine_comparison,chrome_independence,browser_resource_report,discovery_routing,engine_verification,engine_bench_obscura_moli,engine_bench_playwright_browsers,engine_bench_chromium}.json`;
`web/src/components/EngineManagementSection.jsx`. (`git status --short` = 70 entries; nothing committed.)

## 7. Remaining limitations / not done

* No non-Chrome engine qualified for forms/upload/auth/submission/confirmation; candidate sessions
  remain Chrome-only.
* Firefox blocked by a headless launch failure on macOS 27.3.1 ("Could not find profile folder").
* Moli timed out (25 s) on a heavy JS job-detail page; Obscura took 7.7 s on the same page.
* Playwright WebKit/Chromium are memory-heavy (214–271 MB idle; 2.8–4.7 GB at 4 workers) — use
  lightweight engines for discovery volume; WebKit/Chromium are the Chromium-free/Chrome-free fallback.
* Resource history graphs: readers (`resourceHistory`) and alerts exist, but the governor does not yet
  write `logs/browser/resource_history.jsonl` samples (chart left empty, not simulated).
* `Application form preview`/Stagehand/semantic-fill rollout phases not exercised in this pass.
* Screenshot assertions and tab-leak soak were not re-run in this pass.
* Dashboard JSX not visually regression-tested in a live browser session.

## 8. Production synchronization plan & rollback

`docs/SYNC-PLAN.md` (generated by `scripts/ops/sync_plan.py --live ~/.mk-autoapply-live`):
80 files added, 33 modified, 12 protected live-only paths — **nothing copied**, live `VERSION` still
1.0.42, `STOP` present, cron paused. Rollback steps: `docs/BROWSER-ROLLBACK.md`
(`browser_modes.py restore`, `engine_admin.py demote`, `browser_manager.py repair`, `git checkout --`).

## 9. Recommended next upgrade

1. Qualify one non-Chromium engine for **form preparation** in an isolated synthetic profile
   (WebKit or Obscura), then wire the automation router into the live supervisor.
2. Add `resource_history.jsonl` sampling in the governor so the dashboard history graph is real.
3. Resolve Firefox on this macOS version (or pin an older Playwright Firefox) before evaluating it.
