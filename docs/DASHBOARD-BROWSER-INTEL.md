# Dashboard — Browser Intelligence tab (P5)

The private admin console dashboard (`web/` React app served by `scripts/web/web_server.py`)
now has a **Browser Intel** tab fed by a `browserIntelligence` section in `/api/overview`.
The section is built by `scripts/web/browser_intel_data.py` (`build_browser_intelligence(root)`).

## What the tab shows

| Panel | Data | Source |
|---|---|---|
| Resource governor | state (`green/yellow/orange/red/recovery`), available memory %, automation RSS MB, load/core, process count; computed limits apply / discovery / engine with bases | `core.orchestration.resources.ResourceGovernor` + `ExecutionConfig` (reads `config.yaml` if present) |
| Engine catalogue & routing | one row per engine in `ENGINE_CATALOG` (installed, routable/`available`, reason, discovery, application, kind, pinned version) | `core.automation.registry.EngineRegistry().describe_all()` |
| Lightweight engine processes | managed engine pid/port/age/RSS/CDP health, idle-eligible count, orphan count/pids | `core.orchestration.engine_hygiene.inspect_engines()` |
| Engine benchmark | workloads passed/total, idle & peak RSS, launch/shutdown seconds, 4-worker aggregate RSS, CPU seconds; benchmark timestamp/repeats/orphans | `docs/bench/engine_bench.json` (`docs/HEADLESS-ENGINE-BENCHMARKS.md`) |
| Verification review queue | pending reconciliation count, per-state counts, attempt rows (attempt id, platform, state, sanitized URL) | `core.verification.ledger.read_ledger` + `pending_reconciliation` (`logs/verification` or `MK_VERIFICATION_DIR`) |
| Maintenance | latest maintenance tick timestamp + engine-hygiene counts (managed/orphans/shutdown) | newest `logs/maintenance/maintenance-*.json` |

Every section is defensively wrapped: a missing benchmark file, absent ledger or broken
optional dependency produces an empty/disabled panel instead of breaking the payload.

## Privacy

- Only aggregate/operational metadata is included — no answers, profile values, résumé text,
  cookies or tokens.
- Review-queue URLs have query strings and fragments stripped (`scheme://host/path` only).
- The **public** static snapshot (`scripts/web/build_web_data.py` → `public_snapshot`) keeps
  only the same aggregate fields as before and **excludes** `browserIntelligence`; the tab is
  hidden in the public build and appears only in the authenticated private console
  (`/api/overview` requires the admin session).

## Commands

```
# private console (serves the built web/dist + /api/overview with browserIntelligence)
python scripts/web/web_server.py            # see --help for port/token options

# rebuild the front-end after changes (subpath base matches the GitHub Pages build)
cd web && npm run lint && VITE_BASE=/mk-autoapply/ npm run build

# regenerate the public static snapshot (stays aggregate-only, no browser intelligence)
python scripts/web/build_web_data.py

# optional data sources the tab reads
python scripts/ops/bench_engines.py --repeats 3 --out docs/bench/engine_bench.json
MK_VERIFICATION_LEDGER=1 <campaign run>     # populates logs/verification
python scripts/ops/maintenance_tick.py --engine-hygiene --apply
```

## Status

- IMPLEMENTED, LOCALLY VERIFIED: `scripts/web/browser_intel_data.py` (11 tests in
  `tests/test_browser_intel_data.py`: engine rows/flags, governor limits/snapshot, benchmark
  summary + missing handling, ledger review queue with URL sanitization and no-evidence leaks,
  maintenance report, composition privacy check, overview inclusion + public-snapshot exclusion).
- Front-end: new `web/src/components/BrowserIntelSection.jsx`, tab in `web/src/App.jsx`
  (hidden when the payload has no section); `npm run lint` clean; `VITE_BASE=/mk-autoapply/
  npm run build` succeeds and the web/dist asset test passes.
- Not done in this pass: no server-side live push (the tab uses `/api/overview` like other
  sections), no candidate-execution controls were added (existing console controls unchanged),
  no screenshot/visual regression test of the tab.
