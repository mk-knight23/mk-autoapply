# Technology Adoption Matrix

Evaluated against Python `3.12.16` on Apple Silicon (`darwin`, 16 GB RAM), cost constraints (`₹0` / no paid APIs), and existing engine architecture (`MK AutoApply v1.0.78`).

| Technology | Status | Verdict | Rationale |
|---|---|---|---|
| Playwright Python (`1.65.3`) + Chrome CDP | Installed (`.venv`) | **KEEP (Primary Live Engine)** | Drives authenticated `9222`/`9223` browser sessions, form filling, uploads, and HITL tabs. |
| `httpx` (`0.28.1`) | Installed + Pinned (`requirements.txt`) | **ADOPTED / UPGRADED** | Now pooled in `core/discovery/http_cache.py` (`32` max connections, `16` keepalive) with `ETag`/`304` support; `3.75x` faster `fetch_json_feed` p50 (`6.33 ms -> 1.69 ms`). |
| `scrapling` (`0.5.4`) | Installed + Pinned (`requirements.txt`) | **KEEP / UPGRADED** | Browserless HTML/JSON-LD extraction (`1933.5 pages/s` baseline parse, `0.001-0.002s` static board); expanded JSON-LD `sameAs`/canonical/`validThrough` handling. |
| `curl_cffi` (`0.17.0`) | Installed + Pinned (`requirements.txt`) | **KEEP / UPGRADED** | TLS impersonation fallback in `_raw_http_get` and secondary ATS / remote board clients, now using persistent `Session` + `cached_get`. |
| `lxml` (`6.2.1`) | Installed (`.venv`) | **KEEP** | Fast XML/HTML parsing backing `scrapling`. |
| `requests` (`2.34.2`) | Installed (`.venv`) | **FALLBACK ONLY** | Retained for compatibility and unit test mocks; live paths route through pooled `httpx`/`curl_cffi`. |
| `lightpanda` (`1.0.10`), `obscura` (`0.2.9`), `moli` (`1.1.35`) | Installed (`core/automation/engines/`) | **KEEP (Read-Only JS Fallback)** | `lightpanda` verified `7/7` in `bench_engines.py` at `30.17 MB` idle / `42.84 MB` peak / `0.133s` launch, strictly for unauthenticated JS discovery fallback. |
| `Scrapy`, `BeautifulSoup4`, `Pydantic`, `Crawl4AI`, `Agent Browser` | Not installed in `.venv` | **REJECTED / DEFERRED** | `AdaptiveDispatcher`, `scrapling`, dataclasses, and Playwright accessibility/DOM inspection already cover functionality with lower memory footprint. |
| Firecrawl / Apify / Browserbase / Steel / Stagehand | External SaaS / Not installed | **REJECTED** | Violates zero-paid-credits and local candidate-data isolation requirements. |
