# Production Synchronization Plan (dev → live runtime)

Generated: 2026-12-24T23:07:57+0530  
Dev: `~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core`  
Live: `~/.mk-autoapply-live`

This is a **review artifact only** — nothing was copied. The live campaign is STOPPED;
applying this plan requires an explicit owner decision and a fresh STOP handoff.

## Files that would be added to the live runtime

- `core/automation/browser_config.py`
- `core/automation/engine_inventory.py`
- `core/automation/engine_metrics.py`
- `core/automation/engines/playwright_browsers.py`
- `core/common/tab_registration.py`
- `core/diagnostics/chrome_independence.py`
- `core/discovery/browser_fallback.py`
- `scripts/ops/bench_compare.py`
- `scripts/ops/bench_discovery_routing.py`
- `scripts/ops/browser_modes.py`
- `scripts/ops/sync_plan.py`
- `tests/__init__.py`
- `tests/fixtures/autojob_api.json`
- `tests/fixtures/autojob_preview.json`
- `tests/fixtures/dashboard_workspace.json`
- `tests/fixtures/discovery/board_v1.html`
- `tests/fixtures/discovery/board_v2.html`
- `tests/fixtures/discovery/feed.json`
- `tests/fixtures/discovery/json_ld.html`
- `tests/fixtures/forms/apply_form.html`
- `tests/fixtures/handler_evidence.json`
- `tests/fixtures/ledger_projection.json`
- `tests/test_autojob_preview.py`
- `tests/test_autojob_stage.py`
- `tests/test_automation_router.py`
- `tests/test_browser_hygiene.py`
- `tests/test_browser_operating_modes.py`
- `tests/test_candidate_isolation_matrix.py`
- `tests/test_chrome_disabled_acceptance.py`
- `tests/test_consolidation_suite.py`
- `tests/test_discovery_preview.py`
- `tests/test_discovery_providers.py`
- `tests/test_discovery_routine_step.py`
- `tests/test_doctor.py`
- `tests/test_evidence_preview.py`
- `tests/test_evidence_scope.py`
- `tests/test_indeed_auth_option_safety.py`
- `tests/test_indeed_confirmation.py`
- `tests/test_indeed_confirmation_ownership.py`
- `tests/test_indeed_pre_submit_gate.py`
- `tests/test_lightweight_discovery_activation.py`
- `tests/test_migrate_roots.py`
- `tests/test_portal_batch_isolation.py`
- `tests/test_portal_cooldown.py`
- `tests/test_portal_handoff_browser_fixture.py`
- `tests/test_portal_handoff_safety.py`
- `tests/test_portal_live_lock.py`
- `tests/test_portal_submission_gate.py`
- `tests/test_privacy_audit.py`
- `tests/test_private_dashboard.py`
- `tests/test_remote_research.py`
- `tests/test_resources.py`
- `tests/test_semantic_forms.py`
- `tests/test_semantic_forms_wiring.py`
- `tests/test_shared_discovery_sync.py`
- `tests/test_simplyhired_orchestration.py`
- `tests/test_tab_lifecycle_p0.py`
- `tests/test_task_queue.py`
- `tests/test_verification_ledger.py`
- `web/src/components/EngineManagementSection.jsx`
- `docs/AUTOJOB_PREVIEW.md`
- `docs/BROWSER-ENGINE-ARCHITECTURE.md`
- `docs/BROWSER-OPERATING-MODES.md`
- `docs/BROWSER-ROLLBACK.md`
- `docs/CHROME-INDEPENDENCE.md`
- `docs/COMPLETION-REPORT-2026-12-24-V1043.md`
- `docs/CONSOLIDATION_RUNBOOK.md`
- `docs/DISCOVERY_PREVIEW.md`
- `docs/ENGINE-COMPATIBILITY-MATRIX.md`
- `docs/ENGINE-QUALIFICATION.md`
- `docs/EVIDENCE_PREVIEW.md`
- `docs/LIGHTWEIGHT-DISCOVERY.md`
- `docs/PRIVATE_DASHBOARD.md`
- `docs/SYNC-PLAN.md`
- `docs/TAB-LIFECYCLE.md`
- `docs/bench/browser_resource_report.json`
- `docs/bench/chrome_independence.json`
- `docs/bench/discovery_routing.json`
- `docs/bench/engine_bench_chromium.json`
- `docs/bench/engine_bench_obscura_moli.json`
- `docs/bench/engine_bench_playwright_browsers.json`
- `docs/bench/engine_comparison.json`
- `docs/bench/engine_verification.json`

## Files that would be modified

- `core/automation/capabilities.py`
- `core/automation/engines/__init__.py`
- `core/automation/engines/base.py`
- `core/automation/registry.py`
- `core/automation/router.py`
- `core/browser/tab_manager.py`
- `core/common/browser.py`
- `core/common/lifecycle.py`
- `core/direct/generic.py`
- `core/discovery/providers/lightweight_browser.py`
- `core/discovery/providers/official_ats.py`
- `core/discovery/routine_step.py`
- `core/platforms/ats/ashby.py`
- `core/platforms/builtin/driver.py`
- `core/platforms/indeed/driver.py`
- `core/platforms/mygreenhouse/driver.py`
- `core/platforms/portal_handoff.py`
- `core/platforms/ziprecruiter/driver.py`
- `core/runner/workers.py`
- `scripts/ops/bench_engines.py`
- `scripts/ops/browser_manager.py`
- `scripts/ops/engine_admin.py`
- `scripts/ops/probe_engine_live.py`
- `scripts/run.py`
- `scripts/web/browser_intel_data.py`
- `scripts/web/web_server.py`
- `tests/test_browser_engines.py`
- `tests/test_cleanup.py`
- `tests/test_core.py`
- `tests/test_indeed_india.py`
- `tests/test_naukrigulf.py`
- `tests/test_orchestration.py`
- `web/src/App.jsx`
- `web/src/components/BrowserIntelSection.jsx`
- `web/src/data/snapshot.json`

## Protected live-runtime paths (never overwritten)

- `CAMPAIGN.md`
- `STATUS.md`
- `STOP`
- `VERSION`
- `account-holds.json`
- `answers.json`
- `applications.csv`
- `campaign_parallel.yaml`
- `config.yaml`
- `profile.json`
- `queue_state.json`
- `resume.pdf`

## Files present only in the live runtime (preserved as-is)

- none

## Suggested reviewed apply (manual, after approval)

```bash
rsync -avn --exclude '__pycache__' --exclude '*.pyc' ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/core/ ~/.mk-autoapply-live/core/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/scripts/ ~/.mk-autoapply-live/scripts/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/tests/ ~/.mk-autoapply-live/tests/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/web/src/ ~/.mk-autoapply-live/web/src/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/docs/ ~/.mk-autoapply-live/docs/
# (dry-run with -n first; drop -n only after reviewing this plan)
```

Never sync: `answers.json`, `profile.json`, `applications.csv`, `logs/`, `queue/`,
`user_data/`, `campaign*.yaml`, `STOP`/`PAUSE`, `state/`, `backups/`, `.venv`.

## Verification after a future apply

1. live `VERSION` matches the reviewed version;
2. `logs/orchestrator/state.json` STOP state unchanged; 3. `.venv/bin/python -m unittest
tests.test_tab_lifecycle_p0 tests.test_browser_operating_modes` inside the live root;
4. `scripts/ops/browser_modes.py --root . show` reports the same mode as before.
