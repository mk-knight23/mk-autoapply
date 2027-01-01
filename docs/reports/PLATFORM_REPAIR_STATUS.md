# Platform Repair Status (`v1.0.78`)

**Scope constraint**: No new platforms or ATS providers added. Repairs are strictly within existing integrations.

| Platform / Family | Status | Upgrades / Repairs Applied in `v1.0.78` |
|---|---|---|
| **Greenhouse / Lever / Ashby (Official API Discovery)** | Repaired & Accelerated | Pooled `httpx` + `304` `ETag`/`Last-Modified` conditional caching (`core/discovery/http_cache.py`), `AdaptiveDispatcher` (`8` workers, `3` per-origin) in `scrape_ats_boards.py` & `OfficialATSProvider`, batch `record_overflow_urls` with URL canonicalization. |
| **Ashby ATS Driver (`core/platforms/ats/ashby.py`)** | Repaired | Routed every post-baseline exit through `finalize_submission_outcome()` (`lifecycle.py`) to record verification ledger state and release `submission_pending` tab locks reliably; added `confirmation_baseline_unavailable` to `failure_taxonomy.py`. |
| **MyGreenhouse (`core/platforms/mygreenhouse/driver.py`)** | Repaired | Unified post-baseline returns via `finalize_submission_outcome()` so validation errors, captchas, verification walls, and unknown outcomes clean up tab state & ledger consistently. |
| **SmartRecruiters / Breezy / BambooHR (`ats_secondary`)** | Repaired | Switched `_get()` to pooled `cached_get(..., prefer_curl=True)` and added offset pagination (`offset`, `totalFound`) to `smartrecruiters_feed()`. |
| **Remote Boards (`remotive`, `himalayas`, `arbeitnow`)** | Repaired | Added parallel feed fetching & parallel `resolve_ats_destination()`, offset pagination on `fetch_himalayas()`, pre-redirect URL dedupe, word-boundary `_matches_keywords()`, and batch `record_overflow_urls()`. |
| **Indeed (`core/platforms/indeed/driver.py`, `discover_indeed.py`)** | Repaired | Wired `QueryRotationCursor` across `keywords_list`; added `locked_path()` + batch `record_overflow_urls()` to `discover_indeed.py`. |
| **SimplyHired (`core/platforms/simplyhired/driver.py`)** | Repaired | Added `"GB": "www.simplyhired.co.uk"` to `HOSTS`. |
| **HiringCafe (`discover_hiringcafe.py`)** | Repaired | Added `locked_path()` file locking around `portal_hiringcafe.jsonl` writes and re-checked existing IDs inside lock. |
| **Direct Career Resolver (`core/direct/resolver.py`)** | Repaired | Fixed Step C `careers_url` cache lookup + `max_age_sec` TTL and expanded `http_probe()` HTML read from `2 KB` to `64 KB`. |
| **Web / HTML Listing Extraction (`DiscoveryManager`, `ScraplingProvider`)** | Repaired | Auto-fetch HTML for URL-only `html_listing` requests; `urljoin` relative URL resolution; JSON-LD `sameAs`/canonical/`validThrough` expiration and multi-location support; deduplication against card selectors. |
