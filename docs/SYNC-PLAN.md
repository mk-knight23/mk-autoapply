# Production Synchronization Plan (dev → live runtime)

Generated: 2026-12-28T13:50:40+0530  
Dev: `~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core`  
Live: `~/.mk-autoapply-live`

This is a **review artifact only** — nothing was copied. The live campaign is STOPPED;
applying this plan requires an explicit owner decision and a fresh STOP handoff.

## Files that would be added to the live runtime

- `core/automation/browser_config.py`
- `core/automation/engine_inventory.py`
- `core/automation/engine_metrics.py`
- `core/automation/engines/playwright_browsers.py`
- `core/common/rate_limits.py`
- `core/common/tab_registration.py`
- `core/diagnostics/chrome_independence.py`
- `core/discovery/browser_fallback.py`
- `core/orchestration/engine_routing.py`
- `scripts/ops/bench_compare.py`
- `scripts/ops/bench_discovery_routing.py`
- `scripts/ops/bench_dynamic_questions.py`
- `scripts/ops/bench_form_preparation.py`
- `scripts/ops/bench_semantic_forms.py`
- `scripts/ops/browser_modes.py`
- `scripts/ops/candidates_report.py`
- `scripts/ops/platform_health.py`
- `scripts/ops/platform_verify.py`
- `scripts/ops/schedule_tick.py`
- `scripts/ops/soak_tabs.py`
- `scripts/ops/sync_plan.py`
- `scripts/ops/validate_stagehand.py`
- `tests/__init__.py`
- `tests/fixtures/autojob_api.json`
- `tests/fixtures/autojob_preview.json`
- `tests/fixtures/dashboard_workspace.json`
- `tests/fixtures/discovery/board_v1.html`
- `tests/fixtures/discovery/board_v2.html`
- `tests/fixtures/discovery/feed.json`
- `tests/fixtures/discovery/json_ld.html`
- `tests/fixtures/forms/apply_form.html`
- `tests/fixtures/forms/dynamic_questions.html`
- `tests/fixtures/handler_evidence.json`
- `tests/fixtures/ledger_projection.json`
- `tests/test_answer_coverage_wave4_20261228.py`
- `tests/test_answer_rules_20261228.py`
- `tests/test_ashby_confirmation_20261228.py`
- `tests/test_ats_hardening_20261228.py`
- `tests/test_autojob_preview.py`
- `tests/test_autojob_stage.py`
- `tests/test_automation_router.py`
- `tests/test_browser_hygiene.py`
- `tests/test_browser_operating_modes.py`
- `tests/test_candidate_isolation_matrix.py`
- `tests/test_candidate_roots_20261228.py`
- `tests/test_candidates_report_20261228.py`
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
- `tests/test_mygreenhouse_verification_20261228.py`
- `tests/test_platform_health_20261228.py`
- `tests/test_platform_verify_20261228.py`
- `tests/test_platforms_20261228.py`
- `tests/test_platforms_misc_20261228.py`
- `tests/test_platforms_wave3_20261228.py`
- `tests/test_portal_batch_isolation.py`
- `tests/test_portal_cooldown.py`
- `tests/test_portal_handoff_browser_fixture.py`
- `tests/test_portal_handoff_safety.py`
- `tests/test_portal_live_lock.py`
- `tests/test_portal_submission_gate.py`
- `tests/test_privacy_audit.py`
- `tests/test_private_dashboard.py`
- `tests/test_rate_limits.py`
- `tests/test_remote_research.py`
- `tests/test_resources.py`
- `tests/test_router_preferences_p2.py`
- `tests/test_schedule_tick_20261228.py`
- `tests/test_semantic_forms.py`
- `tests/test_semantic_forms_wiring.py`
- `tests/test_shared_discovery_sync.py`
- `tests/test_simplyhired_orchestration.py`
- `tests/test_supervisor_engine_routing.py`
- `tests/test_tab_lifecycle_p0.py`
- `tests/test_task_queue.py`
- `tests/test_verification_ledger.py`
- `tests/test_wf_hc_questions_20261228.py`
- `web/src/components/EngineManagementSection.jsx`
- `docs/AUTOJOB_PREVIEW.md`
- `docs/BROWSER-ENGINE-ARCHITECTURE.md`
- `docs/BROWSER-OPERATING-MODES.md`
- `docs/BROWSER-RETIREMENT.md`
- `docs/BROWSER-ROLLBACK.md`
- `docs/CHROME-INDEPENDENCE.md`
- `docs/COMPLETION-REPORT-2026-12-24-V1043.md`
- `docs/CONSOLIDATION_RUNBOOK.md`
- `docs/DISCOVERY_PREVIEW.md`
- `docs/ENGINE-COMPATIBILITY-MATRIX.md`
- `docs/ENGINE-QUALIFICATION-HARNESSES.md`
- `docs/ENGINE-QUALIFICATION.md`
- `docs/EVIDENCE_PREVIEW.md`
- `docs/LIGHTWEIGHT-DISCOVERY.md`
- `docs/PRIVATE_DASHBOARD.md`
- `docs/RATE-LIMITS-AND-BACKOFF.md`
- `docs/SUPERVISOR-ROUTER-INTEGRATION.md`
- `docs/SYNC-PLAN.md`
- `docs/TAB-LIFECYCLE.md`
- `docs/bench/browser_resource_report.json`
- `docs/bench/chrome_independence.json`
- `docs/bench/discovery_routing.json`
- `docs/bench/dynamic_questions_qualification.json`
- `docs/bench/engine_bench_chromium.json`
- `docs/bench/engine_bench_obscura_moli.json`
- `docs/bench/engine_bench_playwright_browsers.json`
- `docs/bench/engine_comparison.json`
- `docs/bench/engine_verification.json`
- `docs/bench/form_preparation_qualification.json`
- `docs/bench/semantic_forms_phase_ab.json`
- `docs/bench/soak_tabs.json`
- `docs/bench/stagehand_validation.json`

## Files that would be modified

- `core/automation/capabilities.py`
- `core/automation/engines/__init__.py`
- `core/automation/engines/base.py`
- `core/automation/engines/moli.py`
- `core/automation/registry.py`
- `core/automation/router.py`
- `core/browser/tab_manager.py`
- `core/candidates/storage.py`
- `core/common/browser.py`
- `core/common/form_filler.py`
- `core/common/lifecycle.py`
- `core/common/logger.py`
- `core/direct/generic.py`
- `core/discovery/providers/lightweight_browser.py`
- `core/discovery/providers/official_ats.py`
- `core/discovery/routine_step.py`
- `core/orchestration/resources.py`
- `core/orchestration/supervisor.py`
- `core/orchestration/workers.py`
- `core/platforms/ats/ashby.py`
- `core/platforms/ats/greenhouse.py`
- `core/platforms/ats/overflow.py`
- `core/platforms/builtin/driver.py`
- `core/platforms/indeed/driver.py`
- `core/platforms/mygreenhouse/driver.py`
- `core/platforms/naukrigulf/driver.py`
- `core/platforms/portal_handoff.py`
- `core/platforms/wellfound/driver.py`
- `core/platforms/ziprecruiter/driver.py`
- `core/runner/workers.py`
- `scripts/ops/bench_engines.py`
- `scripts/ops/browser_manager.py`
- `scripts/ops/direct_apply_pass.py`
- `scripts/ops/engine_admin.py`
- `scripts/ops/probe_engine_live.py`
- `scripts/run.py`
- `scripts/web/browser_intel_data.py`
- `scripts/web/web_server.py`
- `tests/test_browser_engines.py`
- `tests/test_cleanup.py`
- `tests/test_company_guard.py`
- `tests/test_core.py`
- `tests/test_indeed_india.py`
- `tests/test_naukrigulf.py`
- `tests/test_orchestration.py`
- `web/src/App.jsx`
- `web/src/components/BrowserIntelSection.jsx`
- `web/src/data/snapshot.json`
- `docs/SEMANTIC-FORMS.md`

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
