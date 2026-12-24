# Engine Qualification (V1.0.43)

Qualification is **operation-scoped** and stored outside both repos in
`~/.mk-autoapply-eval/state/qualification.json` (`MK_ENGINE_QUALIFICATION` override).

```json
{
  "lightpanda": {"status": "promoted", "version": "1.0.10", "scope": "discovery_only",
                 "promoted_at": "...", "evidence": "..."}
}
```

## States

`NOT_INSTALLED` → `INSTALLED` → `BENCHMARK_REQUIRED` → `FIXTURE_QUALIFIED` → `DISCOVERY_ONLY`
/ `INSPECTION_ONLY` / `FORM_PREPARATION` / `APPLICATION_QUALIFIED`; plus `DISABLED`
(administrative), `DEGRADED`, `QUARANTINED` (qualification file `status: degraded|quarantined`).

Derivation (`core/automation/registry.py::qualification_state`):
* not installed → `NOT_INSTALLED`
* administratively disabled → `DISABLED`
* qualification file `status: promoted` with `scope` → mapped state (`discovery_only` →
  `DISCOVERY_ONLY`, `inspection_only` → `INSPECTION_ONLY`, `form_preparation` →
  `FORM_PREPARATION`, `application_qualified` → `APPLICATION_QUALIFIED`, `fixture_qualified` →
  `FIXTURE_QUALIFIED`)
* `status: quarantined` / `degraded` → `QUARANTINED` / `DEGRADED`
* benchmark-required engine without promotion → `BENCHMARK_REQUIRED` (not routable)
* everything else → `INSTALLED`

Benchmark-required set: `lightpanda`, `obscura`, `moli`, `firefox`, `webkit`,
`playwright_chromium`.

## Scope gates (never inferred)

`core/automation/browser_config.py::engine_permitted` blocks workflows outside the scope:

| Scope | discovery | rendering | form inspection | application prep | authenticated | submission |
|---|---|---|---|---|---|---|
| discovery_only | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |
| inspection_only | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ |
| form_preparation | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| application_qualified | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| discovery_and_application (legacy Chrome/Playwright) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| benchmark_required | ✗ (only in `experimental`) | | | | | |

Discovery success never grants submission authority.

## Required evidence before promotion

1. binary installed & launches reproducibly; 2. 7/7 synthetic fixture workloads
(`scripts/ops/bench_engines.py`, ≥3 repeats); 3. clean shutdown, no orphan processes;
4. resource measurement (idle/peak RSS, CPU seconds); 5. at least one read-only public probe
(`scripts/ops/probe_engine_live.py`) for discovery scopes; 6. operation-level verification
recorded in `docs/bench/engine_verification.json`. Application/submission qualification
additionally requires authenticated + evidence + isolation verification (not met by any
non-Chrome engine today).

## Current state (2026-12-24, this host)

| Engine | State | Scope | Evidence |
|---|---|---|---|
| lightpanda | DISCOVERY_ONLY | discovery_only | 7/7 fixtures; idle 30.2 MB; live read-only public board probe; production routine run (49 job links, 2.0 s) |
| obscura | DISCOVERY_ONLY | discovery_only | 7/7 fixtures; idle 24.6 MB; live read-only Greenhouse posting probe (16.2k chars) |
| moli | DISCOVERY_ONLY | discovery_only | 7/7 fixtures; idle 41.7 MB; live read-only board probe (2.8 s); heavy job-detail page timed out at 25 s |
| webkit | FORM_PREPARATION | form_preparation (synthetic form fixture 10/10; discovery + rendering) | live read-only board probe (2.6 s); `docs/bench/form_preparation_qualification.json` |
| playwright_chromium | FORM_PREPARATION | form_preparation (synthetic form fixture 10/10; discovery + rendering) | 7/7 fixtures; `docs/bench/form_preparation_qualification.json` |
| firefox | BENCHMARK_REQUIRED | — | installed (Firefox 159.0) but headless launch fails on this host ("Could not find profile folder") — blocked, not promoted |
| chrome_headless | INSTALLED (benchmark baseline) | benchmark_only | 7/7 fixtures; idle 813 MB |
| chrome_cdp / playwright_cdp | INSTALLED | discovery_and_application | unchanged legacy Chrome path; the only qualified application engine |

## Admin commands

```bash
.venv/bin/python scripts/ops/engine_admin.py list
.venv/bin/python scripts/ops/engine_admin.py promote obscura --scope discovery_only --evidence "docs/bench/..."
.venv/bin/python scripts/ops/engine_admin.py demote moli
```
Demotion writes `{engine: null}` (removed) → engine returns to `BENCHMARK_REQUIRED`.
