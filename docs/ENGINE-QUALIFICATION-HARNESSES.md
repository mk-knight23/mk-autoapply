# Qualification Harnesses (V1.0.43+)

| Harness | What it measures | Artifact |
|---|---|---|
| `scripts/ops/bench_engines.py` | 7-workload fixture benchmark (discovery/rendering): pass/fail, RSS, CPU, launch, 4-worker aggregate, orphan check | `docs/bench/engine_bench*.json` |
| `scripts/ops/probe_engine_live.py [--screenshot]` | One read-only public page: title/text extraction, optional PNG screenshot | console JSON / `docs/bench/engine_verification.json` |
| `scripts/ops/bench_discovery_routing.py` | Production discovery routine end-to-end against public boards + a public JS board page (dry-run, temp state root) | `docs/bench/discovery_routing.json` |
| `scripts/ops/bench_form_preparation.py` | Synthetic `tests/fixtures/forms/apply_form.html`: inspect_form, validate before/after fill, fill_field, select_option, upload_file (synthetic PDF), screenshot, no-submission guard, clean teardown | `docs/bench/form_preparation_qualification.json` |
| `scripts/ops/bench_dynamic_questions.py` | Synthetic conditional form `dynamic_questions.html`: hidden until trigger, reveal + required detection at two levels, conditional fill, validate, screenshot, no-submission guard (webkit + playwright_chromium 11/11) | `docs/bench/dynamic_questions_qualification.json` |
| `scripts/ops/soak_tabs.py` | Tab-registry soak (200 admit→register→release cycles → 0 open tabs, closed-record pruning) + engine soak (repeated launch/render/teardown → stable RSS, 0 orphans) | `docs/bench/soak_tabs.json` |
| `scripts/ops/bench_semantic_forms.py` | Snapshot + deterministic classifier on a 16-control synthetic form; Phase B with `MK_SEMANTIC_FORMS=1` observation capture | `docs/bench/semantic_forms_phase_ab.json` |
| `scripts/ops/validate_stagehand.py` | Offline policy validation of the optional Stagehand wrapper (redaction, output validation, disabled default), zero model spend | `docs/bench/stagehand_validation.json` |
| `scripts/ops/bench_compare.py` | Composes engine comparison + resource report from bench JSONs | `docs/bench/engine_comparison.json`, `browser_resource_report.json` |
| `scripts/ops/browser_modes.py independence --write` | Chrome/Chromium independence matrix + measured percentages | `docs/CHROME-INDEPENDENCE.md`, `docs/bench/chrome_independence.json` |
| `scripts/ops/sync_plan.py` | Dev → live runtime diff plan (never copies) | `docs/SYNC-PLAN.md` |

Promotion rule: an engine's scope is raised only after the relevant harness passes and the evidence
is recorded in `docs/bench/engine_verification.json` + the qualification file (`engine_admin.py promote
--scope ... --evidence ...`). Discovery qualification never implies form or submission authority.
