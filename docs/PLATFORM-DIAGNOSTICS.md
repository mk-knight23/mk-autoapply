# Platform Diagnostics

`mk doctor` = `scripts/ops/mk_doctor.py` + `core/diagnostics/doctor.py`.
Read-only by default, timeout-bounded per check, isolated failures, JSON output, redaction.

```
.venv/bin/python scripts/ops/mk_doctor.py            # human summary
.venv/bin/python scripts/ops/mk_doctor.py --json     # machine readable
.venv/bin/python scripts/ops/mk_doctor.py --check cdp --check candidates
.venv/bin/python scripts/ops/mk_doctor.py --connectors [--json]
.venv/bin/python scripts/ops/mk_doctor.py --list-checks
```

Checks (all read-only): `version`, `python`, `dependencies`, `cdp` (probe 9222–9224),
`candidates` (registry rows + STOP flags), `shared_catalog` (read-only SQLite),
`resource_governor`, `task_queue`, `discovery_providers`, `automation_engines`,
`maintenance` (latest report age), `git_state`.

Guarantees (from Agent Reach's diagnostic pitfalls):
- read-only — no writes, no repairs, no config mutation, no browser launch;
- per-check timeout (default 6 s; `--timeout` override) — a hung check is reported as
  `fail timeout` and remaining checks still run;
- exceptions inside a check become `fail` with the exception type/message, never abort;
- secrets/PII redacted recursively (`password`, `token`, `api_key`, `secret`, `cookie`,
  `authorization`, `session`, `email`, `answers`, `profile`, …) and e-mail addresses masked;
- exit code 0 unless a check reports `fail`.

## Connector registry (`core/diagnostics/connectors.py`)

Builds one row per platform from `core/common/platform_registry.PLATFORMS`: name, version
(app VERSION), status/health, discovery/application operations, auth requirement, browser
requirement, supported engines (from `EngineRegistry`), primary-ecosystem/disabled flags,
limitations. No network calls. `connector_summary()` aggregates by health.

## Live run on this host (2026-12-24, read-only)

```
[mk doctor] read_only=True summary={'ok': 11, 'warn': 1, 'fail': 0, 'skipped': 0}
  OK      version              1.0.40
  OK      python               3.12.16
  OK      dependencies         core deps present
  WARN    cdp                  0/3 candidate CDP ports up
  OK      candidates           2 candidate(s)
  OK      shared_catalog       1224 active / 1224 total shared jobs
  OK      resource_governor    mode=green
  OK      task_queue           0 task(s)
  OK      discovery_providers  3/5 available: httpx, official_ats, scrapling
  OK      automation_engines   4/13 available: human_review, official_api, playwright_native, verified_driver
  OK      maintenance          latest report maintenance-20261224.json (0.2h old)
  OK      git_state            HEAD 85ab1a6, 77 modified path(s)
```

Status: IMPLEMENTED, LIVE VERIFIED (read-only run above). Repair commands intentionally
not implemented — diagnostics stay separate from maintenance/cleanup scripts.
