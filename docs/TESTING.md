# Test suites — what runs, what skips, and why

Two commands cover the default gate (same as CI):

```bash
python -m unittest discover -s tests            # ~1,073 tests, ~90 s
python -m pytest -q                             # (mk-handler-pilot) ~280 tests, ~6 s
```

CI also runs the browser suite (`MK_BROWSER_TESTS=1`) after installing Chromium:

```bash
MK_BROWSER_TESTS=1 python -m unittest \
    tests/test_greenhouse_browser.py tests/test_browser_integration.py tests/test_e2e_form_fill.py
```

## Skipped tests (about 30 in a plain run) — every skip has a gate, not a silent failure

| Gate | What it protects | How to run it |
|---|---|---|
| `MK_BROWSER_TESTS` unset | Real Chromium/Playwright page tests (Greenhouse/Ashby fixtures, tab lifecycle, e2e form fill) | `MK_BROWSER_TESTS=1 python -m unittest tests/test_greenhouse_browser.py tests/test_browser_integration.py tests/test_e2e_form_fill.py` (needs `playwright install chromium`) |
| `MK_ENGINE_TESTS` unset | Live engine integration suites (lightpanda/obscura/moli CDP round-trips) | `MK_ENGINE_TESTS=1 ...` with the engine binary installed |
| Lightpanda binary not installed | `tests/test_lightweight_discovery_activation.py::LiveLightweightDiscoveryActivationTests` (`skipUnless(resolve_engine_binary("lightpanda"))`) | install release v1.0.10 under `~/.mk-autoapply-eval/engines` |
| Playwright/Chromium unavailable | Chromium-only assertions that need a browser | install Playwright Chromium |
| `web/dist` not built | Dashboard bundle checks | `cd web && VITE_BASE=/mk-autoapply/ npm run build` |
| Sibling `gmail_handler` package missing | One cross-repo isolation test (wrong-mailbox evidence must never match) | run inside an env where `mk-gmail-handler` is installed |

Notes:

- The CI job installs Chromium, so the browser suite runs there and does not skip.
- `scrapling==0.5.4` and `psutil==7.1.3` are declared dependencies (dev / runtime) so the
  discovery-provider tests and process-lifecycle tests run everywhere, including Linux CI.
- Never satisfy a failure by widening a skip: a skip must name a missing optional capability.
- The pytest suite in `mk-handler-pilot` has no skipped tests; its ledger test uses a
  synthetic 10,001-row fixture instead of the private `applications.csv`.
