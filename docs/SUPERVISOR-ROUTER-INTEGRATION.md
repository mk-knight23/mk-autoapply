# Supervisor ↔ Engine Router Integration (V1.0.45 working set)

The legacy supervisor (`core/orchestration/supervisor.py`) starts workers without consulting the
engine router. `core/orchestration/engine_routing.py` adds an **opt-in** gate so the browser
operating mode + qualification model can be enforced at worker-launch time, with zero behaviour
change by default.

## Flags

| Env var | Default | Effect |
|---|---|---|
| `MK_SUPERVISOR_ENGINE_ROUTING=1` | off | **Enforce**: a discovery/application worker is not started when the router reports `NO_COMPATIBLE_ENGINE` for that workflow under the current mode/qualification |
| `MK_SUPERVISOR_ROUTING_ADVISORY=1` | off | **Advisory**: record the router decision per worker start (never blocks) |

With neither set, `engine_routing.worker_gate()` returns `(True, {})` immediately — identical to
the pre-integration behaviour.

## Where it hooks

* `Supervisor._start_non_apply()` — before each pending discovery worker start:
  `worker_gate(root, worker_kind="discovery", platform=<origin>, worker_id=<id>)`.
* `Supervisor._start_apply()` — before each pending apply worker start:
  `worker_gate(root, worker_kind="application", ...)`, evaluated after the pause/stop and
  per-origin concurrency checks (order preserved: stop/pause → router → per-origin cap).

## Decision log

Every non-noop decision is appended to `<root>/logs/browser/supervisor_routing.jsonl` as one JSON
line `{at, worker_id, worker_kind, platform, workflow, engine, mode, allowed, missing_capability,
recommended_action, reason}`. Identical consecutive decisions per root are deduplicated so the
log stays small. Use it to compare "what the router would pick" with what the legacy path does
before enabling enforcement.

## Enabling safely (future, owner-approved)

1. Run with `MK_SUPERVISOR_ROUTING_ADVISORY=1` for a full working day alongside normal workers;
   review `supervisor_routing.jsonl` — expect `official_ats`/`httpx`/`scrapling` for discovery and
   `verified_driver`/`official_api` for applications under `mode: auto`.
2. Set `mode: no_google_chrome` (discovery still resolves to browserless/lightweight; application
   workers would be blocked — expected, because no non-Chrome engine is qualified for
   authenticated submission).
3. Enable `MK_SUPERVISOR_ENGINE_ROUTING=1` only together with a mode whose routing matches the
   intended behaviour; watch for `allowed: false` lines and the `recommended_action`.
4. Rollback: unset the flag (no config change) or `browser_modes.py restore`.

## What is still NOT wired

* Drivers do not consult the router for engine selection (they use Chrome CDP via `get_context`;
  the mode gate in `ensure_chrome_open` already refuses Chrome launches under blocking modes).
* Application workers remain Chrome-only: with `no_google_chrome`/`chromium_free` the enforcement
  flag will legitimately block them (no compatible engine) — that is the intended fail-closed
  behaviour, not a bug.
* Nothing here was activated in the live runtime; `~/.mk-autoapply-live` keeps `STOP` and its
  paused cron jobs.
