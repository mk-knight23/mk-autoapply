# Dependency Decisions

Version state after this integration pass (dev repo `.venv`, Python 3.12.16, macOS arm64):

| Package | Before | After | License | Decision |
|---|---|---|---|---|
| playwright | 1.65.3 | 1.65.3 | Apache-2.0 | Keep; upgrade to 1.66.1 deferred until drivers re-verified |
| requests | 2.34.2 | 2.34.2 | Apache-2.0 | Keep |
| PyYAML | 6.0.4 | 6.0.4 | MIT | Keep |
| pypdf | 7.4.2 | 7.4.2 | BSD-3-Clause | Keep |
| curl_cffi | 0.17.0 | 0.17.0 | MIT | Keep as fallback only |
| **httpx** | absent | 0.28.1 (+httpcore 1.0.9, h11 0.16.0, anyio 4.16.0) | BSD-3-Clause | Added — browserless public feed fetching |
| **psutil** | absent | 7.1.3 | BSD-3-Clause | Added — RSS reporting in benchmarks/diagnostics (governor stays stdlib) |
| **scrapling** | absent | 0.5.4 (+lxml 6.2.1, cssselect 1.6.0, msgspec 0.23.0, tld 0.13.2, w3lib 2.6.0, frostwork 0.2.2) | BSD-3-Clause | Added — parser + adaptive relocation only (fetchers unusable: missing `playwright_blocker`) |
| selenium | absent | absent | — | Not installed; detected if present |
| crawl4ai | absent | absent | Apache-2.0 | Not installed; architecture adopted locally |
| firecrawl SDK | absent | absent | AGPL-3.0 server / SDK varies | Not installed; plain HTTP client to hosted API, disabled by default |
| agent-browser CLI | absent | absent | Apache-2.0 | Not installed; snapshot concept implemented in `core/forms` |
| BrowserSkill | absent | absent | MIT | Not installed; concept deferred |

Monthly mandatory cost target: **₹0**. Every added package is open source and free; the only
paid provider (Firecrawl) is disabled unless `MK_ENABLE_FIRECRAWL=1` **and**
`FIRECRAWL_API_KEY` are set, and sends only public URLs.

## Dependency decision matrix

| Feature | Source | Decision | Where |
|---|---|---|---|
| Public ATS board JSON discovery | existing `scripts/scrape/scrape_ats_boards.py` | **D. Already available** → wrapped | `core/discovery/providers/official_ats.py` |
| HTTP JSON feed discovery | httpx/requests | **A. Direct dependency** | `core/discovery/providers/httpx_provider.py` |
| HTML listing extraction + adaptive relocation | Scrapling 0.5.4 parser | **A. Direct dependency** | `core/discovery/providers/scrapling_provider.py` |
| JSON-LD JobPosting extraction | own implementation | **C. Independent implementation** | same file |
| Memory-adaptive dispatching / bounded concurrency / streaming | Crawl4AI architecture | **C. Independent implementation** | `core/discovery/dispatcher.py` |
| Multi-page crawl provider | Crawl4AI library | **B. Optional integration** (disabled default) | `core/discovery/providers/crawl4ai_provider.py` |
| Site map / career-page discovery | Firecrawl hosted API | **B. Optional integration** (disabled default, mock verified) | `core/discovery/providers/firecrawl_provider.py` |
| Semantic form snapshot + refs + invalidation | Agent Browser concept | **C. Independent implementation** on existing Playwright | `core/forms/snapshot.py` |
| Deterministic field classification | own rules | **C. Independent implementation** | `core/forms/classifier.py` |
| Evidence-backed submission verification | SolidWorks skill concept | **C. Independent implementation** | `core/verification/ledger.py` |
| Read-only diagnostics + connector registry | Agent Reach concept | **C. Independent implementation** | `core/diagnostics/` |
| Engine selection + fallback policy | own design | **C. Independent implementation** | `core/automation/` |
| Session-scoped permissions | DSH Windows MCP concept | **E/G. Deferred** — existing candidate consent/STOP gates unchanged; no new permission store yet | next phase |
| Assisted authenticated browser connector | BrowserSkill | **G. Unsafe until isolation tests** — deferred, disabled | next phase |
| Dwarf Fortress Tools | unavailable repo | **F/G. Rejected** | — |

## Why Playwright was not upgraded

Local `playwright==1.65.3` drives the single shared Chrome CDP session used by every live
driver and the parallel supervisor. Upstream `v1.66.1` could change CDP behaviour; the upgrade
needs a live regression run against the candidate portals which is out of scope for an
offline engineering pass. Recorded as DEFERRED in `docs/BROWSER-ENGINES.md`.

## Rollback

- Remove the three added packages: `.venv/bin/python -m pip uninstall -y httpx psutil scrapling lxml cssselect msgspec tld w3lib frostwork httpcore h11 anyio`.
- New modules are additive (`core/discovery`, `core/automation`, `core/forms`, `core/verification`, `core/diagnostics`); no existing module was modified except additive CHANGELOG/documentation entries. Reverting is `git checkout -- <path>` plus deleting the new paths.
