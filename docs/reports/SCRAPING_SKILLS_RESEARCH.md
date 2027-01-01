# Web Scraping Skills Catalogue Research (`awesome-web-scraping-skills`)

- **Source Inspected**: `https://github.com/The-Web-Scraping-Insider/awesome-web-scraping-skills` (`data/skills.yaml`, `2026-12-31` snapshot, `96` entries across `9` categories)
- **Scope Constraint**: Platforms and candidates are frozen (`MK-0001` & `MK-0002` only); third-party skills are treated as reference material until reviewed; zero candidate PII, cookies, or credentials sent externally.

## Category Classification Summary

| # | Category | Classification | Notes |
|---|---|---|---|
| 1 | Browser automation | `EXISTING_EQUIVALENT` / `DIRECTLY_APPLICABLE` | `playwright==1.65.3` + Chrome CDP (`9222`) + `core/automation/engines/` (`lightpanda 1.0.10`, `obscura 0.2.9`, `moli 1.1.35`) cover live and lightweight workloads. |
| 2 | Crawling, search and extraction | `DIRECTLY_APPLICABLE` | Adopted conditional HTTP (`ETag`/`Last-Modified` `304`), pooled `httpx`, `ScraplingProvider` + JSON-LD extraction, and `AdaptiveDispatcher` parallelism. |
| 3 | Open-source scraping libraries | `EXISTING_EQUIVALENT` | `scrapling==0.5.4`, `lxml==6.2.1`, `httpx==0.28.1`, and `curl_cffi==0.17.0` are already installed in `.venv`. |
| 4 | Scraper development and SDKs | `REUSABLE_ENGINEERING_PATTERN` | Patterns (SSRF public-URL guards, schema validation, adaptive element relocation) map cleanly into `core/discovery/`. |
| 5 | General scraping guides | `REUSABLE_ENGINEERING_PATTERN` | Word-boundary matching, incremental HTTP caching, and offset pagination applied directly. |
| 6 | Scraping APIs | `DEFERRED` / `UNSUITABLE` | Commercial scraping SaaS/APIs rejected under the zero-paid-credits and local-execution constraints. |
| 7 | Prebuilt scrapers and feeds | `UNRELATED` / `DEFERRED` | New platform/source onboarding is frozen. |
| 8 | Platform-specific skills | `EXISTING_EQUIVALENT` / `DEFERRED` | Existing supported platform adapters are retained and repaired in place (`indeed`, `ziprecruiter`, `wellfound`, `mygreenhouse`, `simplyhired`, `hiringcafe`, ATS drivers). |
| 9 | Proxy-related skills | `UNSUITABLE` | Proxy rotation and anti-bot bypass techniques are excluded by safety policy. |
