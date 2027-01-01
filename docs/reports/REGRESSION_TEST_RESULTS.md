# Regression Test Results (`v1.0.79`)

Verified across `v1.0.78` full suite (`1280` tests) and post-hotfix `v1.0.79` full verification + `test_version` after all code edits.

## 1. Static Checks & Compilation

- **Bytecode Compile**: `.venv/bin/python -m compileall -q core scripts` -> exited `0` (zero errors).
- **Linter (`ruff check`)**: `.venv/bin/ruff check` across all 19 modified/created modules (`core/discovery/http_cache.py`, `core/discovery/providers/base.py`, `core/discovery/providers/official_ats.py`, `core/discovery/schema.py`, `core/discovery/manager.py`, `core/discovery/providers/scrapling_provider.py`, `core/direct/resolver.py`, `core/platforms/ats/overflow.py`, `core/platforms/ats_secondary/client.py`, `core/common/target_roles.py`, `core/common/eligibility.py`, `core/common/lifecycle.py`, `core/common/failure_taxonomy.py`, `core/candidates/discovery_store.py`, `scripts/scrape/scrape_ats_boards.py`, `scripts/scrape/scrape_remote_boards.py`, `scripts/tools/discover_indeed.py`, `scripts/tools/discover_hiringcafe.py`, `tests/test_scraping_automation_upgrade_20270101.py`) -> `All checks passed!`.

## 2. Automated Test Suite

- **Full Suite Command**: `.venv/bin/python -m unittest discover -s tests -q`
- **Observed Result**: `Ran 1281 tests in 76.303s` -> **`OK (skipped=32)`** (`0` failures, `0` errors).
- **Version / Web Snapshot Consistency (`tests.test_version`) & Upgrade Tests**: `Ran 14 tests in 1.659s` -> **`OK`**.
- **New Upgrade Test Module (`tests/test_scraping_automation_upgrade_20270101.py`)**: `8` test cases covering:
  - Conditional `ETag` (`304`) revalidation, TTL cache short-circuit, SSRF blocking (`127.0.0.1` rejected unless `allow_local=True`)
  - Batch `record_overflow_urls()` canonical URL deduplication
  - `smartrecruiters_feed()` & `fetch_himalayas()` offset pagination + pre-redirect `seen_urls` filtering
  - `CareerCache` Step C `careers_url` lookup + TTL expiration
  - `DiscoveryManager` URL-only auto-fetch, JSON-LD canonical/multi-location/`validThrough` expiration, and `urljoin`
  - Word-boundary role filters (`_phrase_hit`, `_matches_role_term`, `_matches_keywords`, `"Prompt Engineer"` eligibility, `"GB"` SimplyHired host)
  - `finalize_submission_outcome()` verification ledger + tab lock release
