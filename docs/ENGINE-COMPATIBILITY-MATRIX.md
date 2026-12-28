# Engine Compatibility Matrix (V1.0.43)

Measured on this host (macOS 27.3.1 arm64, 16 GB, Playwright 1.65.3) with
`scripts/ops/bench_engines.py` on identical fixtures (`tests/fixtures/engines`, 7 workloads:
static board, hydrate, fetch, paged, closed, redirect, detail). Raw: `docs/bench/engine_bench*.json`.

## Browser engines — fixtures

| Engine | Family | Fixtures | Idle RSS | Peak RSS | Launch | CPU s | 4-worker aggregate RSS | Qualified for |
|---|---|---|---|---|---|---|---|---|
| lightpanda 1.0.10 | lightweight | 7/7 | 30.2 MB | 44.0 MB | 0.18 s | 0.47 | 161.7 MB | discovery only |
| obscura 0.2.9 | lightweight | 7/7 | 24.6 MB | 45.5 MB | 0.03 s | 0.50 | 134.5 MB | discovery only |
| moli 1.1.35 | lightweight | 7/7 | 41.7 MB | 84.5 MB | 0.14 s | 0.57 | 230.4 MB | discovery only |
| webkit (Playwright) | webkit | 7/7 | 213.8 MB | 251.8 MB | 6.97 s | 0.94 | 2843.4 MB | discovery only |
| playwright_chromium | chromium | 7/7 | 270.7 MB | 432.5 MB | 2.58 s | 1.48 | 4696.0 MB | discovery only |
| chrome_headless (isolated) | google_chrome | 7/7 | 813.5 MB | 977.4 MB | 0.44 s | 2.29 | — | benchmark baseline only |
| firefox (Playwright 159.0) | firefox | launch blocked | — | — | — | — | — | not qualified |
| httpx | browserless | 2/7 (static only, by design) | — | — | — | — | — | discovery |

Firefox: binary installed under `~/.mk-autoapply-eval/browsers`; headless launch exits 1 with
`Could not find profile folder` on this macOS build (reproduced directly and via Playwright,
with temp and persistent profiles). Recorded as BLOCKED, not promoted.

## Workflow compatibility (policy + verification)

✓ = qualified and verified · q = qualified but operation not evidenced in this pass ·
✗ = not qualified / blocked.

| Workflow | Chrome (CDP) | Lightpanda | Obscura | Moli | WebKit | Firefox | Playwright Chromium |
|---|---|---|---|---|---|---|---|
| public job discovery | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ (blocked) | ✓ |
| ATS board discovery (API/HTTPX) | n/a (browserless) | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ |
| JavaScript rendering | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ |
| screenshot generation | ✓ | ✗ (no capability) | ✓ (PNG 1280×720) | ✗ (layout off by default) | ✓ (PNG 1280×720) | ✗ | ✓ (PNG 1280×720) |
| form inspection | ✓ | ✗ | ✗ | ✗ | ✓ (synthetic) | ✗ | ✓ (synthetic) |
| file upload | ✓ | ✗ | ✗ | ✗ | ✓ (synthetic PDF) | ✗ | ✓ (synthetic PDF) |
| dynamic question completion | ✓ | ✗ | ✗ | ✗ | ✓ (synthetic conditional) | ✗ | ✓ (synthetic conditional) |
| authenticated workflows | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| application preparation | ✓ | ✗ | ✗ | ✗ | ✓ (synthetic, no submit) | ✗ | ✓ (synthetic, no submit) |
| application preparation / submission | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ (submission) |
| confirmation verification | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |

`screenshot_generation` is verified on a read-only public board (`probe_engine_live.py --screenshot`):
obscura 1280×720 (14 KB), webkit 1280×720 (92 KB), playwright_chromium 1280×720 (75 KB). lightpanda
raises `CapabilityError` (no screenshot support). moli's default launch disables renderer layout, so
`Page.captureScreenshot` is unsupported unless `MoliEngine(layout=True)` is used (higher cost, unverified).

## Read-only public probes (no login, single public page)

| Engine | URL | Result |
|---|---|---|
| lightpanda | production routine, `boards.greenhouse.io/anthropic` | 49 job links extracted, 1.9–2.0 s |
| obscura | `job-boards.greenhouse.io/anthropic/jobs/5437172008` | title + 16,178 chars, 7.7 s, 51 MB |
| moli | `boards.greenhouse.io/anthropic` | title + 4,579 chars, 2.8 s (heavy job detail page timed out at 25 s) |
| webkit | `boards.greenhouse.io/anthropic` | title + 4,480 chars, 2.6 s, 247 MB |
| playwright_chromium | fixtures only | 7/7 |

## Chrome-family dependency (from docs/CHROME-INDEPENDENCE.md)

* Discovery / rendering operations: Chrome-free alternatives qualified (lightweight + WebKit).
* Application, forms, uploads, authenticated workflows, submission, confirmation: **Google Chrome
  required** — no non-Chrome engine qualified; candidate sessions live only in Chrome CDP 9222.
