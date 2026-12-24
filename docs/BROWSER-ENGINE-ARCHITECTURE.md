# Browser Engine Architecture (V1.0.43)

Status: implemented and tested in the development repository. Live campaign remains STOPPED;
nothing here has been activated in `~/.mk-autoapply-live`.

## Layers

```
workflow / driver request
        │
        ▼
core/automation/browser_config.py     operating modes, family restrictions, per-engine enable,
        │                              scope, preferences, rollback snapshots
        ▼
core/automation/registry.py           EngineRegistry: probes, availability, qualification state
        │
        ▼
core/automation/router.py             AutomationRouter: deterministic priority + permission gates
        │                              → RouteDecision (engine, reason, mode, workflow,
        │                                missing_capability, recommended_action)
        ▼
discovery providers / engines
        ├── core/discovery/providers/{official_ats,httpx,scrapling,lightweight_browser}.py
        ├── core/automation/engines/{lightpanda,obscura,moli,chrome,playwright_browsers}.py
        └── core/common/browser.py (Google Chrome CDP, candidate profile)
```

## Engine contract (`core/automation/engines/base.py`)

`BrowserEngine` ABC: `initialize`, `check_health`, `get_capabilities`, `launch`, `connect`,
`create_session`, `create_context`, `new_page`, `navigate`, `wait_for_ready`, `get_title`,
`get_html`, `get_text`, `get_markdown`, `query_selector`, `query_all`,
`evaluate_javascript`, `capture_snapshot`, `capture_screenshot`, `inspect_form`, `fill_field`,
`select_option`, `upload_file`, `validate_form`, `capture_evidence`, `close_page`,
`close_context`, `close_session`, `shutdown`, `get_resource_usage`.

Unsupported operations raise typed `CapabilityError` (never silently emulate).

Implementations:

| Engine | Class | Transport | Notes |
|---|---|---|---|
| lightpanda | `LightpandaEngine` (CDP) | local subprocess, CDP | discovery only, promoted |
| obscura | `ObscuraEngine` (CDP) | local subprocess, CDP | discovery only, promoted |
| moli | `MoliEngine` (CDP) | local subprocess, CDP | discovery only, promoted |
| webkit | `PlaywrightBrowserEngine` | Playwright WebKit | discovery only, promoted |
| playwright_chromium | `PlaywrightBrowserEngine` | Playwright Chromium | discovery only, promoted |
| firefox | `PlaywrightBrowserEngine` | Playwright Firefox | installed, launch blocked on this host |
| chrome_headless | `ChromeHeadlessEngine` | isolated Google Chrome | benchmark baseline only |
| Google Chrome CDP | `core/common/browser.py` | persistent automation Chrome on CDP 9222 | unchanged legacy path |

## Registry states

`NOT_INSTALLED`, `INSTALLED`, `BENCHMARK_REQUIRED`, `FIXTURE_QUALIFIED`, `DISCOVERY_ONLY`,
`INSPECTION_ONLY`, `FORM_PREPARATION`, `APPLICATION_QUALIFIED`, `DISABLED`, `DEGRADED`,
`QUARANTINED` — see `core/automation/registry.py` and docs/ENGINE-QUALIFICATION.md.

## Routing precedence

1. global safety restrictions (mode / family toggles)
2. candidate permissions (`candidate_browser_allowed`)
3. browser-family restrictions
4. platform capability requirements (task kind, `browser_allowed`, memory pressure)
5. operating mode
6. explicit preferences (`preferences[workflow]`)
7. engine qualification (registry availability)
8. resource availability (governor, admission)
9. performance history (ordering only)

No compatible engine → the decision is `human_review` with
`reason` prefixed `NO_COMPATIBLE_ENGINE: missing_capability=...`,
`missing_capability` and `recommended_action` populated. Disabled engines are never chosen.

## Discovery hierarchy

`official_ats` (public board JSON) → `httpx` → `scrapling` (static HTML) → qualified
lightweight/full browser (`lightweight_browser` provider → Lightpanda/Obscura/Moli, or
Playwright browsers). The ATS-board routine only invokes the browser fallback for boards that
returned zero jobs and for configured public JS career pages
(`core/discovery/browser_fallback.py`). Static fetch (`_static_fetch`) feeds the browserless
extractor first so a browser is not launched when static HTML suffices.

## Legacy compatibility

`core/common/browser.py::get_context` keeps the Chrome CDP contract unchanged, but now:
* acquires tabs through `TabManager` (admission → create → register → release/keep-warm);
* refuses to launch Google Chrome when the operating mode forbids it.
Drivers keep using Playwright page objects; extra tabs/popups go through
`core/common/tab_registration.py`.
