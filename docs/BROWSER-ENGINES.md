# Browser Engines & Lifecycle

## Current state

- Primary application engine: **Playwright 1.65.3** attached to one persistent Chrome per candidate over
  CDP (`core/common/browser.py`, ports 9222/9223/9224). `get_context()` closes only tabs it
  created and never calls `browser.close()` on a CDP attach. Verified existing behaviour.
- Native Playwright-managed persistent contexts exist as the non-CDP branch of
  `get_context(keep_open=False)`.
- Engine presence/availability is reported read-only by `core/automation/registry.py`
  (installed package version, CLI on PATH, CDP `/json/version` probe with 600 ms timeout).

## Lightweight engines — installed in an isolated evaluation tree (2026-12-24)

Installed **outside both repos** under `~/.mk-autoapply-eval/engines/` (override: `MK_ENGINE_DIR`).
Pinned upstream releases; sha256 recorded from the downloaded artifact (upstream publishes no
checksums in release notes, so integrity = sha256 recorded + binaries execute and pass fixture tests).

| Engine | Release | License | Install path | Artifact sha256 |
|---|---|---|---|---|
| Lightpanda | `lightpanda-io/browser` v1.0.10 (2026-12-18) | AGPL-3.0 | `engines/lightpanda-1.0.10` | `b9d5c9ed8473f46e76e86fabe8fcb5d8b4e16311cfc300b455e39d20849ddb2e` |
| Obscura | `h4ckf0r0day/obscura` v0.2.9 (2026-12-10), default render build, **no stealth** | Apache-2.0 | `engines/obscura/obscura` | `4b3dbc9326c935954c6e7f7f119d5e0919b7e9c8647e713f415b87bd036813ca` |
| Moli | `lexmount/moli` v1.1.35 (2026-12-23) | MIT / Apache-2.0 | `engines/moli/moli-v1.1.35-aarch64-apple-darwin/moli` | `ecf4d74bfef27025376b2682b0a84b92ca82251b9c43a44f519b42620fe60dae` |

Stagehand (optional AI layer) is installed only in an isolated venv:
`~/.mk-autoapply-eval/venvs/stagehand` (`stagehand==4.5.0`, PyPI, Python >=3.11). Not a runtime
dependency; the core venv does not import it.

Not installed / not used: stealth build variants (policy: no fingerprint manipulation or
restriction evasion), Browser Use, Skyvern, Steel, Browserless, cloud browsers, browser39.

## Engine layer (`core/automation/engines/`)

| Module | Purpose |
|---|---|
| `base.py` | `BrowserEngine` contract, `EngineCapability` flags, `CapabilityError`, `PageSnapshot`, `JOB_CARDS_JS` extraction probe |
| `process_manager.py` | Centralized subprocess ownership: atomic port reservation (never 9222/9223/9224), PID + start-time registry (`~/.mk-autoapply-eval/run/processes.json`), graceful→forced shutdown, orphan inspection, per-process-tree RSS/CPU |
| `cdp_engine.py` | Shared CDP implementation: spawn managed process → wait `/json/version` → Playwright `connect_over_cdp` → navigate/snapshot/evaluate → verified shutdown |
| `lightpanda.py` | `lightpanda serve --host 127.0.0.1 --port N` (public discovery only) |
| `obscura.py` | `obscura serve --port N` + `--allow-private-network` only when fixtures are local (never for public targets) |
| `moli.py` | `moli serve --host 127.0.0.1 --port N` (+ optional `--layout`) |
| `chrome.py` | Headless Chrome baseline (`--headless=new`, temp profile, isolated CDP port) — full-browser reference for benchmarks |

Capability policy: lightweight engines are `discovery_allowed=True`, `application_allowed=False`,
and `supports_file_upload / supports_dynamic_forms / supports_authenticated_sessions /
supports_final_submission = False`. Calling any unsupported operation raises `CapabilityError`
(never silently emulated). CDP compatibility alone never enables application capabilities.

## Engine routing & qualification gate

- `core/automation/capabilities.py` catalog now includes `lightpanda`, `obscura`, `moli`
  (kind `browser_cdp`, discovery=True, application=False, requires_browser=True).
- Discovery priority: `official_ats → httpx → scrapling → crawl4ai → lightpanda → obscura → moli
  → playwright_native → playwright_cdp → firecrawl → human_review`. Application priority is unchanged
  (lightweight engines are not in it).
- **`benchmark_required` gate**: installed is not routed. `registry.engine_qualification(name)`
  returns allowed only when `MK_ENABLE_<NAME>=1` or the qualification file
  (`MK_ENGINE_QUALIFICATION` or `~/.mk-autoapply-eval/state/qualification.json`) records
  `{"<name>": {"status": "promoted", "version": "..."}}`. Default state for all three: installed,
  `available=false`, reason `benchmark_required`. Promotion is a deliberate operator action via
  `scripts/ops/engine_admin.py promote <engine> --version X --evidence <benchmark path>`.

## Admin commands

From the core repo with `.venv/bin/python`:

```
scripts/ops/engine_admin.py list                 # installed / pinned version / qualification state
scripts/ops/engine_admin.py health               # live managed engine processes (pid/port/rss/cpu)
scripts/ops/engine_admin.py orphans              # engine binaries running outside the registry
scripts/ops/engine_admin.py shutdown             # graceful stop of all managed engine processes
scripts/ops/engine_admin.py cleanup [--kill-orphans]
scripts/ops/engine_admin.py promote <engine> --version X --evidence docs/bench/engine_bench.json
scripts/ops/engine_admin.py demote <engine>      # back to benchmark_required
scripts/ops/engine_admin.py route discover       # show router decision + reasons
scripts/ops/bench_engines.py --out docs/bench/engine_bench.json   # reproducible local benchmark
```

Rollback: `engine_admin.py demote <engine>` (or `rm ~/.mk-autoapply-eval/state/qualification.json`)
returns the router to Playwright-only; no production driver imports a lightweight engine.

## What changed in this pass

Nothing in `core/common/browser.py` was modified — the live campaign drivers and supervisor
depend on its exact tab/ownership semantics. New browser-adjacent work is additive:

- engine capability catalog + read-only probes (`core/automation/`)
- semantic form snapshots run **inside the existing Playwright page** via `page.evaluate`
  (no second browser, no extra CDP client) — `core/forms/snapshot.py`
- lightweight engines + managed process lifecycle + qualification gate (`core/automation/engines/`,
  `core/automation/registry.py`)
- optional Stagehand policy wrapper (`core/automation/stagehand_assistant.py`, disabled by default)
- reproducible engine benchmark (`scripts/ops/bench_engines.py`) and admin CLI
  (`scripts/ops/engine_admin.py`)
- benchmark results: `docs/HEADLESS-ENGINE-BENCHMARKS.md`, raw JSON `docs/bench/engine_bench.json`

## Playwright upgrade to 1.66.1 — DEFERRED

Upstream released v1.66.1 (`2f0ecd695e14`). Upgrading requires re-running every live portal
driver (ATS family, Indeed/SimplyHired, ZipRecruiter, NaukriGulf) against the shared Chrome
profile and re-validating `get_context` tab semantics. That needs an interactive window with
the owner; not performed in this offline pass. Recorded as DEFERRED, not silently skipped.

## Not installed / not activated

| Engine | State | Reason |
|---|---|---|
| Selenium | absent, detected if installed | no driver path needs it today |
| Agent Browser CLI | absent | snapshot concept implemented natively; CLI adapter optional |
| BrowserSkill | absent | requires extension + per-candidate isolation tests; disabled by default |
| Firecrawl cloud browser | disabled | paid; not needed for browserless discovery |
| Browser Use / Skyvern / Steel / Browserless / cloud browsers | not installed | no measured benefit yet; local-first policy |
| Obscura stealth builds | excluded | policy: no stealth / fingerprint manipulation |

## Browser lifecycle rules (existing, still enforced)

- one persistent Chrome per candidate; max 2 active candidate Chromes on this 16 GB host;
- idle Chrome closed by `core/orchestration/browser_hygiene.py` (0 tabs + no runner only);
- global resource governor gates new browser workers (see `docs/RESOURCE_GOVERNOR.md`);
- adaptive snapshots/discovery never launch a browser (`browser_launches: 0` in benchmarks);
- lightweight engines never run on candidate ports 9222/9223/9224 and never touch candidate
  profiles; they serve public discovery fixtures/public pages only.
