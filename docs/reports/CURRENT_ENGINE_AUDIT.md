# Current Engine Audit (`v1.0.77` -> `v1.0.78`)

Audited `core/discovery/`, `core/direct/`, `core/platforms/`, `core/common/`, `core/candidates/`, `scripts/scrape/`, `scripts/tools/`, `scripts/run.py`, and `requirements.txt`.

## Deficiencies Identified & Resolved in `v1.0.78`

1. **Unpooled Stateless HTTP & Missing Conditional Caching**:
   - `fetch_url_with_httpx()` instantiated a new `httpx.Client` per request; `scrape_ats_boards._board_get`, `ats_secondary.client._get`, `scrape_remote_boards`, and `resolver.http_probe` performed uncached synchronous calls without `ETag` / `If-None-Match` (`304`).
   - **Fix**: Added `core/discovery/http_cache.py` (`pooled_get`, `cached_get` with SSRF guard + atomic `logs/http_cache.json`).
2. **Sequential Bottlenecks & Unpaginated Feeds**:
   - `scrape_ats_boards()` looped sequentially across configured boards and wrote overflow records one item at a time (`O(N²)` JSONL scans).
   - `scrape_remote_boards()` called `resolve_ats_destination()` sequentially and resolved redirects even for URLs already in `seen_urls`.
   - `smartrecruiters_feed()` and `fetch_himalayas()` fetched only the first page.
   - **Fix**: Parallelized via `AdaptiveDispatcher`, pre-filtered `seen_urls`, added batch `record_overflow_urls()`, and added offset pagination to SmartRecruiters and Himalayas.
3. **Resolver & Extraction Defects**:
   - `resolve_career_target()` Step C dropped `careers_url` cache hits whenever `job_url`/`listing_title` were absent; `http_probe()` truncated HTML at `2 KB`.
   - `DiscoveryManager` raised `missing_html` for URL-only `html_listing` requests.
   - `_extract_json_ld()` risked using non-URL `identifier` values, missed `validThrough` expiration checks, and kept only `jobLocation[0]`.
   - **Fix**: Fixed Step C + `max_age_sec` TTL, increased `http_probe` read to `64 KB`, added URL-only auto-fetch in `DiscoveryManager`, upgraded JSON-LD extraction, and switched `normalize_job()` relative paths to `urljoin`.
4. **Role Filter False Positives & Missing Cursor Rotation**:
   - `target_roles._phrase_hit`, `discovery_store._matches_role_term`, and `scrape_remote_boards._matches_keywords` allowed partial-word matches (e.g. `"ai"` inside `"email"`/`"retail"`, `"it analyst"` inside `"credit analyst"`).
   - `indeed/driver.py` restarted from `keywords_list[0]` without rotating queries; `simplyhired/driver.py` omitted `"GB"`.
   - **Fix**: Enforced word-boundary regexes consistently, added `QueryRotationCursor` rotation on Indeed, added `"GB"` (`www.simplyhired.co.uk`) to `HOSTS`.
5. **Verification Ledger & Multi-Candidate Env Isolation**:
   - `ashby.py` and `mygreenhouse/driver.py` bypassed `finalize_submission_outcome()` (risking locked `submission_pending` state on abort/baseline failure).
   - `scripts/run.py` did not export `MK_LOG_DIR`, `MK_VERIFICATION_DIR`, `MK_FORMS_AUDIT_DIR`, `MK_TAB_STATE_ROOT`, or candidate-scoped `platform_limits.json` path into `_rl.gate_and_report()`.
   - **Fix**: Added `finalize_submission_outcome()` across both drivers, extended `_EMPTY_REQUIRED_JS` for required radio groups/checkboxes, and exported isolated candidate env directories in `scripts/run.py`.
