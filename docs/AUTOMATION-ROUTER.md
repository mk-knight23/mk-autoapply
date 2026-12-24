# Automation Router

`core/automation/` selects the cheapest reliable engine for each task, records why, and
restricts fallback to safe situations.

## Components

- `capabilities.py` — `ENGINE_CATALOG`: descriptor for every engine
  (`official_ats`, `httpx`, `scrapling`, `crawl4ai`, `official_api`, `verified_driver`,
  `playwright_native`, `playwright_cdp`, `selenium`, `agent_browser`, `browser_skill`,
  `firecrawl`, `human_review`).
- `registry.py` — `EngineRegistry`: read-only availability probes (package presence/version,
  CLI on PATH, one local `GET http://127.0.0.1:<port>/json/version` for CDP). Probes never
  launch a browser, open a tab or edit config.
- `router.py` — `AutomationRouter.route(task_kind, context)` → `RouteDecision` (engine,
  reason, priority index, fallbacks tried, context subset). Decisions are appended to a JSONL
  log when configured; only allow-listed context keys are persisted (no PII).
- `policies.py` — `may_fallback(error_category, irreversible)`.

## Priority

Discovery: `official_ats → httpx → scrapling → crawl4ai → playwright_native →
playwright_cdp → firecrawl → human_review`.

Application/preparation: `official_api → verified_driver → playwright_native →
playwright_cdp → selenium → agent_browser → browser_skill → human_review`.

## Context constraints

| Context key | Effect |
|---|---|
| `browser_allowed` (default true) | false excludes every browser engine |
| `memory_pressure` | `orange`/`red` excludes browser engines |
| `external_allowed` (default false) | required for `firecrawl` |
| `platform_api_available` / `platform_driver_available` | gate `official_api` / `verified_driver` |
| `candidate_id` | required for `playwright_cdp` and `browser_skill` (ownership) |
| `live_submission_allowed` | for `submit_application`: false → `human_review`, `irreversible=true` |
| `irreversible` / `after_submit_intent` | disables fallback entirely |

## Fallback rules (hard)

- Allowed only when the failure is *before* an irreversible operation and is not a site
  restriction.
- Refused for `captcha`, `rate_limit`, `access_restricted`, `auth_wall`,
  `account_restricted`, `bot_wall` — the router never switches engines to evade a restriction;
  it escalates to `human_review`.
- Refused after any `submit_application` intent (`irreversible`).

## Current engine availability on this host (`mk doctor`)

4/13 available: `human_review`, `official_api`, `playwright_native`, `verified_driver`.
`playwright_cdp` unavailable while no candidate Chrome is running; `selenium`,
`agent_browser`, `browser_skill`, `crawl4ai`, `firecrawl` are not installed/disabled (by
design). Status: IMPLEMENTED, LOCALLY VERIFIED. Discovery providers are wired into
`routine.py` / `maintenance_tick.py` through `core/discovery/routine_step.py` with a
`ProviderRegistry(admission=governor_admission(governor))` hook; routing application tasks
through `AutomationRouter` in the live supervisor is still DEFERRED (next integration step).
