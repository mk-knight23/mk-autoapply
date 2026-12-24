# Open-Source Automation Research (2026-12-24)

Scope: ten upstream repositories evaluated for the MK AutoApply multi-candidate automation
upgrade, plus one implementation reference. Facts below were pulled from the public GitHub API
by `scripts/ops/upstream_research.py` and stored in `docs/upstream_repos.json`; nothing was
cloned or installed from unofficial mirrors, and no upstream code was copied into this repo.

| Repository | License | Stars | Latest release | Latest commit (reviewed) | Decision |
|---|---|---|---|---|---|
| microsoft/playwright | Apache-2.0 | 103,326 | v1.66.1 | `2f0ecd695e14` | Keep as primary engine (local 1.65.3; upgrade deferred) |
| D4Vinci/Scrapling | BSD-3-Clause | 110,458 | v0.5.4 | `5ada7ab81b4e` | **Integrated** parser + adaptive relocation (0.5.4 installed) |
| unclecode/crawl4ai | Apache-2.0 | 89,372 | v0.9.7 | `ae5bf8403c68` | Architecture adopted (adaptive dispatcher); package not installed |
| vercel-labs/agent-browser | Apache-2.0 | 56,772 | v0.45.1 | `4afc37cda839` | Snapshot concept implemented natively; CLI adapter deferred |
| Tencent/BrowserSkill | MIT | 11,217 | cli-v0.7.1 | `8ba0eb651c35` | Concept only; experimental adapter deferred |
| firecrawl/firecrawl | AGPL-3.0 | 223,638 | v2.11.0 | `25528c1c5e87` | Optional hosted map client, disabled by default; AGPL server not used |
| Panniantong/Agent-Reach | MIT | 123,358 | v1.6.3 | `af15a76c4a1d` | Diagnostics/connector architecture implemented |
| wzyn20051216/solidworks-automation-skill | MIT | 3,555 | v2.2.0 | `07704974cbff` | Verification architecture implemented (no CAD deps) |
| helloHub1212/dsh-windows-mcp | MIT | 4,166 | v0.2.24 | `bd706441898c` | Permission-model reference; no Windows deps |
| Luna44493/dwarf-fortress-tools | — | — | — | — | **Unavailable (404)** — rejected |
| Reqeique/auto-apply (reference) | MIT | 1 | — | `d3f2f4b4106d` | Reference reading only (ATS form patterns) |

## What was adopted, by problem

| Problem | Adopted | Status |
|---|---|---|
| Browser needed for public job listings | Browserless discovery (Scrapling parser + httpx + ATS JSON) | IMPLEMENTED, LOCALLY VERIFIED |
| Repeated discovery across candidates | Shared catalog ingest with hashes/provenance | IMPLEMENTED, LOCALLY VERIFIED |
| Memory/CPU surges during discovery | Adaptive dispatcher (bound concurrency, per-origin gates, backoff, admission) | IMPLEMENTED, LOCALLY VERIFIED |
| Website layout changes | Selector profiles + adaptive recovery flagged `needs_review` | IMPLEMENTED, LOCALLY VERIFIED |
| Unclear form structure | Semantic form snapshots + deterministic classifier | IMPLEMENTED, LOCALLY VERIFIED (unit level) |
| Unverified submissions | Evidence-backed verification ledger + retry rules | IMPLEMENTED, LOCALLY VERIFIED |
| Platform/provider health | `mk doctor` read-only diagnostics + connector registry | IMPLEMENTED, LIVE RUN |
| Career-page discovery | Optional Firecrawl map client (disabled by default) | IMPLEMENTED, MOCK VERIFIED |
| Engine selection | AutomationRouter with persisted reasons + safe fallback | IMPLEMENTED, LOCALLY VERIFIED |

## Compatibility findings (real, observed)

- `scrapling==0.5.4` installs cleanly on macOS arm64 / Python 3.12 (`lxml`, `cssselect`,
  `msgspec`, `tld`, `w3lib`, `frostwork`), but `scrapling.fetchers` fails to import in this
  environment: `ModuleNotFoundError: No module named 'playwright_blocker'` (undeclared
  dependency in the wheel). Only `scrapling.parser.Selector` is used; fetching stays on
  httpx/requests. This also means Scrapling's own fetchers/browsers are never launched.
- `Selector.css(...).getall()` returns text handlers, not elements — iteration yields
  `Selector` elements; adaptive `relocate()` returns raw lxml elements. The provider handles
  both shapes (verified in tests).
- Scrapling adaptive relocation is sensitive to removed siblings/changed tags (upstream
  reported limitation): with the new layout fixture the similarity score fell to 33% at the
  40% threshold, so the provider tries 40/25/15% and falls back to a deterministic
  heading+link candidate finder. Every adaptive result is validated (same-host URL, title
  length) and flagged `needs_review`; selectors are never rewritten automatically.
- Local Playwright is 1.65.3 while upstream is 1.66.1. Upgrading Playwright would require
  re-verifying every live portal driver against the shared Chrome profile; deferred
  deliberately (see `docs/DEPENDENCY-DECISIONS.md`).

## Explicitly rejected / not installed

- Dwarf Fortress Tools — repository unavailable (GitHub 404), Windows gaming toolkit, no
  relevance to job automation.
- Firecrawl self-hosted server (AGPL-3.0) — not deployed, not imported; only an opt-in HTTP
  client for the hosted API exists.
- Crawl4AI package — not installed; its browser pool would duplicate MK AutoApply's browser
  management. Its dispatching architecture was re-implemented locally.
- BrowserSkill extension/CLI, Agent Browser CLI, selenium — detected by the engine registry
  when present, no installation performed.
