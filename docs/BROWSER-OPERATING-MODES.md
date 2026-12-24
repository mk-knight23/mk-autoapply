# Browser Operating Modes (V1.0.43)

Configuration lives in `<root>/logs/browser/engine_config.json` (override `MK_BROWSER_CONFIG`),
read by `core/automation/browser_config.py`. Legacy `config.yaml` is untouched; the file is
managed by `scripts/ops/browser_modes.py` or the dashboard Engine Management panel.

## Modes

| Mode | Behaviour |
|---|---|
| `auto` | Lowest-cost qualified engine per operation (default) |
| `chrome_only` | Only Google Chrome + browserless engines; lightweight/independent families blocked |
| `lightweight_first` | Prefer qualified lightweight engines; controlled Chrome fallback |
| `no_google_chrome` | Google Chrome blocked; Playwright Chromium allowed when permitted |
| `chromium_free` | Google Chrome + all Chromium-family + unverifiable-family engines blocked |
| `eco` | Same gates as auto; router keeps browserless engines first and prefers lightweight |
| `experimental` | `benchmark_required` engines allowed for discovery/rendering on isolated synthetic work |
| `manual` | `preferences[workflow] = [engine, ...]` ordering applied after the safety gates |

## Precedence

1. global safety restrictions → 2. candidate permissions → 3. browser-family restrictions →
4. platform capability requirements → 5. operating mode → 6. explicit engine preferences →
7. engine qualification → 8. resource availability → 9. performance history.

Global restrictions and family toggles always win; enabling an engine never grants
operations its qualification scope does not cover (`engine_permitted`).

## Engine enable/disable

`engines[name].enabled` is an *administrative* switch (registry reports
`reason="disabled_by_config"`, qualification `DISABLED`). Qualification (qualification file /
scope) and real availability (binary probe/credentials) are separate gates. Disabling Google
Chrome never uninstalls Chrome; it only blocks launch/attach:

* `ensure_chrome_open()` raises `RuntimeError("Google Chrome launch refused: ... mode_...")`
* router never selects `playwright_cdp` / `chrome_cdp` / Chromium engines under the block.

## Env overrides (read-time, never persisted)

`MK_BROWSER_MODE=<mode>`, `MK_ALLOW_GOOGLE_CHROME=0|1`, `MK_ALLOW_CHROMIUM_FAMILY=0|1`.


## Per-domain preferences and performance history (P2)

`domain_preferences` maps a hostname (exact or suffix match, longest match wins) to an engine
order, applied after the safety/mode gates and before the default priority:

```bash
.venv/bin/python scripts/ops/browser_modes.py domain-pref boards.greenhouse.io lightpanda,moli
```

`use_performance_history` (default `true`) reorders **only within the lightweight tier** by
measured success rate then median latency from `logs/browser/engine_metrics.jsonl` (engines with
no measurements keep their default order). It never moves an engine across cost tiers and never
overrides qualification or mode gates.

## Resource history

The resource governor appends every measured sample to `logs/browser/resource_history.jsonl`
(rotated to the newest 1500 rows; `MK_RESOURCE_HISTORY=0` disables). The dashboard Engine
Management panel renders the measured automation-RSS sparkline from it; when the file is absent
the panel says so instead of drawing simulated data.

## Commands

```bash
.venv/bin/python scripts/ops/browser_modes.py show
.venv/bin/python scripts/ops/browser_modes.py mode chromium_free
.venv/bin/python scripts/ops/browser_modes.py allow-chrome off
.venv/bin/python scripts/ops/browser_modes.py allow-chromium off
.venv/bin/python scripts/ops/browser_modes.py disable lightpanda
.venv/bin/python scripts/ops/browser_modes.py enable lightpanda
.venv/bin/python scripts/ops/browser_modes.py prefer discovery lightpanda,obscura
.venv/bin/python scripts/ops/browser_modes.py restore
.venv/bin/python scripts/ops/browser_modes.py validate
.venv/bin/python scripts/ops/browser_modes.py routes
```

Dashboard (authenticated private console, CSRF header `X-Requested-With: mk-autoapply-admin`):
`POST /api/browser/{mode,engine,family,prefer,restore,cleanup}` and
`GET /api/browser/routes`.

`NO_COMPATIBLE_ENGINE` responses carry `missing_capability` and `recommended_action`; the
action names the exact command or a mode switch to restore capability.
