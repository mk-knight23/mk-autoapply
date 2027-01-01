## [1.0.80] — 2027-01-01

Tightened `http_cache.py` disk persistence bounds (`_DEFAULT_MAX_BODY_BYTES = 80_000`, `_DEFAULT_MAX_CACHE_ENTRIES = 100`) to eliminate multi-worker JSON serialization contention and ~500 MB RSS spikes during concurrent ATS board refreshes.

- **Conditional HTTP Cache Bounds (`core/discovery/http_cache.py`)**:
  - Reduced persisted body cap from `350 KB` to `80 KB` and max cached entries from `300` to `100`, keeping `logs/http_cache.json` compact (`< 2 MB`) across parallel `ats_family_worker` processes while continuing to parse full up-to-`30 MB` ATS JSON payloads without truncation.

## [1.0.79] — 2027-01-01

Production hotfix for large ATS board JSON responses, Lever checkbox false positives, and live screening Q&A rules observed in `v1.0.78`.

- **HTTP Cache Body Limit (`core/discovery/http_cache.py`)**:
  - Raised default `max_bytes` from `2,000,000` to `30,000,000` in `pooled_get()` and `cached_get()` so large Greenhouse/Lever/Ashby company JSON boards (`spacex`, `palantir`, `openai`, `cohere`, `ramp`, `notion`, `veeva`) are parsed completely instead of failing with `JSONDecodeError`.
  - Lowered disk cache persistence cap (`_DEFAULT_MAX_BODY_BYTES = 350_000`, `_DEFAULT_MAX_CACHE_ENTRIES = 300`) so multi-megabyte JSON boards do not bloat `logs/http_cache.json`.
- **Required Field & Q&A Hotfixes (`core/common/form_filler.py`)**:
  - Scoped required radio-group checks in `_EMPTY_REQUIRED_JS` to explicit `fieldset[aria-required="true"], [role="radiogroup"][aria-required="true"]` containers so Lever/Ashby per-option checkbox/radio labels (`"Yes"`) never trigger false-positive `required_field_empty` interventions.
  - Added deterministic owner answers for `1-5` technical scale ratings, percentage-of-time coding, and `"country are you based in"` prompts.

## [1.0.78] — 2027-01-01

Scraping, conditional HTTP caching, parallel discovery, deduplication, verification ledger, and multi-candidate isolation upgrade.

- **Pooled Conditional HTTP (`304` ETag / Last-Modified) & Parallel Discovery** (`core/discovery/http_cache.py`, `core/discovery/providers/base.py`, `core/discovery/providers/official_ats.py`, `core/platforms/ats_secondary/client.py`, `scripts/scrape/scrape_ats_boards.py`, `scripts/scrape/scrape_remote_boards.py`, `requirements.txt`):
  - Added SSRF-guarded shared HTTP connection pooling and atomic on-disk `ETag` / `Last-Modified` (`304`) caching (`core/discovery/http_cache.py`); wired into `fetch_url_with_httpx`, ATS board scraping (`AdaptiveDispatcher` concurrency `8`), secondary ATS feeds (with `smartrecruiters_feed` offset pagination), and remote board discovery (with `fetch_himalayas` offset pagination and pre-redirect URL deduplication).
- **Resolver, Normalization, Overflow Batching & Role Boundaries** (`core/direct/resolver.py`, `core/discovery/schema.py`, `core/discovery/manager.py`, `core/discovery/providers/scrapling_provider.py`, `core/platforms/ats/overflow.py`, `core/common/target_roles.py`, `core/candidates/discovery_store.py`, `core/common/eligibility.py`, `core/platforms/indeed/driver.py`, `core/platforms/simplyhired/driver.py`):
  - Fixed `resolve_career_target` Step C cached `careers_url` lookup + TTL and expanded `http_probe` to 64 KB pooled HTML scans.
  - Added `DiscoveryManager` auto-fetch for URL-only `html_listing` requests, `urljoin` normalization + richer `content_hash`, JSON-LD `sameAs`/canonical/`validThrough` expiration + multi-location parsing, batch `record_overflow_urls` with normalized URL deduplication, word-boundary role matching across modules, `QueryRotationCursor` rotation on Indeed, and `GB` (`simplyhired.co.uk`) host support.
- **Verification Ledger & Multi-Candidate Runtime Isolation** (`core/common/lifecycle.py`, `core/platforms/ats/ashby.py`, `core/platforms/mygreenhouse/driver.py`, `core/common/form_filler.py`, `core/common/failure_taxonomy.py`, `scripts/run.py`):
  - Unified post-submit verification ledger + `submission_pending` tab unlock in `finalize_submission_outcome()` across Ashby and MyGreenhouse; added required radio-group and checkbox checks in `first_empty_required()`; isolated `MK_LOG_DIR`, `MK_VERIFICATION_DIR`, `MK_FORMS_AUDIT_DIR`, `MK_TAB_STATE_ROOT`, `MK_LIMITS_STATE`, and `MK_VERIFICATION_SKIP_PATH` per resolved candidate workspace in `scripts/run.py`.

## [1.0.77] — 2027-01-01

Calibrated `TabManager.enforce_cdp_tab_cap()` thresholds and eviction priority so excess protected/dead/duplicate Chrome tabs close immediately without evicting active worker tabs.

- **Tab Cap Calibration** (`core/browser/tab_manager.py`, `tests/test_audit_fixes_v1066.py`):
  - Raised default excess-tab cap floor from `8` to `14` (tightening to `10` only at `>= 5.5 GB` / critical Chrome RSS instead of `2.5 GB`), and prioritized dead-owner and oldest excess HITL protected tabs ahead of pinned portal (`Wellfound`/`MyGreenhouse`) or active worker tabs.

## [1.0.76] — 2027-01-01

Immediate excess-tab closing in `TabManager` + `supervisor` to prevent Chrome tab/memory runaway, plus debarment Q&A rule.

- **Excess CDP Tab Enforcement** (`core/browser/tab_manager.py`, `core/orchestration/supervisor.py`):
  - Added `TabManager.enforce_cdp_tab_cap()` to reconcile closed CDP targets immediately, close extra blank/duplicate-auth/terminal/dead-owner tabs, and cap open HITL protected tabs (`prot_cap`) and total Chrome tabs (`max_global_managed_tabs`, tightening further under high Chrome RSS) oldest-first while preserving active worker tabs and at least one Chrome page.
  - Wired `enforce_cdp_tab_cap()` into `supervisor._tab_hygiene()` so Chrome tabs never pile up across ATS passes.
- **Screening Q&A Addition** (`core/common/form_filler.py`, `tests/test_audit_fixes_v1066.py`):
  - Added truthful `"No"` response for government debarment / suspension / ineligibility screening questions.

## [1.0.75] — 2027-01-01

Conflict-of-interest, college/university prompt, and language proficiency Q&A additions for MyGreenhouse and SimplyHired/Indeed SmartApply.

- **Screening Q&A Enhancements** (`core/common/answers.py`, `core/common/form_filler.py`, `tests/test_audit_fixes_v1066.py`):
  - Expanded college/university intent matching (`"Please select your college or University:"`) and outside-employment/board-seat conflict-of-interest intent matching.
  - Added truthful `"No"` fallback for outside-employment conflict-of-interest questions and `"English"` fallback for `"languages you are proficient in"`.

## [1.0.74] — 2027-01-01

Dead-PID phantom tab reaping in `TabManager`, Wellfound closed-tab recovery, bounded SmartRecruiters interaction timeouts, and additional pay/location/compliance Q&A rules.

- **Tab Registry Phantom Cleanup** (`core/browser/tab_manager.py`):
  - Added `_reap_dead_phantoms()` and `reconcile_dead_targets()` to close orphaned `RESERVED`, non-protected terminal, and blank-URL (`about:blank`) `PROTECTED` / `SUBMISSION_PENDING` records owned by dead processes inside `admit_new_tab()`, `reserve_tab()`, and `enforce_tab_limits()`, while preserving live HITL protected tabs with real URLs.
- **Wellfound & SmartRecruiters Resilience** (`scripts/run.py`, `core/platforms/ats/smartrecruiters.py`):
  - Wrapped `wellfound.apply_to_job()` with closed-tab recovery via `page_recovery.is_closed_error` + `_ctx.new_page()` so mid-run tab closures recover instead of exiting `rc=1`.
  - Set a bounded 6s default timeout and 5s click timeouts inside `smartrecruiters.apply_to_job()` so `oneclick-ui` elements cannot stall the secondary ATS worker.
- **Screening Q&A Rules** (`core/common/answers.py`, `core/common/form_filler.py`, `tests/test_audit_fixes_v1066.py`):
  - Added `desired annual pay` / `annual pay` salary intent matching, `location (state)` -> `Outside US (<country>)` fallback, and truthful `"No"` answers for government official family/restriction screening questions.

## [1.0.73] — 2027-01-01

Closed-tab recovery for MyGreenhouse and card-board runners, Wellfound direct terminal-skip checkpointing and accurate missing-question attribution, Paylocity/BambooHR/Greenhouse/Recruitee Q&A fixes, The Hub queue locking, and secondary ATS family worker support.

- **Runner Tab-Loss Recovery & Secondary ATS Workers** (`core/runner/workers.py`, `scripts/ops/ats_family_worker.py`):
  - Added `_recover_tab()` recovery across `run_mygreenhouse` and `_run_card_board` so mid-run `TargetClosedError` page closures open a replacement tab instead of crashing `rc=1`.
  - Expanded `scripts/ops/ats_family_worker.py --family` choices to include `workable`, `teamtailor`, `smartrecruiters`, `recruitee`, `breezy`, `bamboohr`, `jazzhr`, and `secondary`.
- **Wellfound & Direct Outcome Checkpointing** (`core/common/outcome_log.py`, `core/platforms/wellfound/driver.py`, `scripts/tools/discover_thehub.py`):
  - Updated `record_direct_result()` to mark deterministic terminal direct skips (`expired_posting`, `no_submit_button`, `career_target_expired`, `career_target_not_found`, `already_applied`, eligibility/qualification/match blockers) completed in `QueueState` so repeated restarts do not re-burn dead offsite URLs.
  - Propagated `missing_out` through `answer_questions()` so `unanswered_required_question` always names unmatched required or option-mismatch labels.
  - Wrapped `discover_thehub.py` queue reads/writes with `core.common.filelock.locked_path`.
- **Screening Q&A & Essay Improvements** (`core/common/answers.py`, `core/common/form_filler.py`, `tests/test_audit_fixes_v1066.py`):
  - Fixed normalized punctuation regexes (`(?:\b|_)hr\b`, `non[- ]?compete`), added `Current Legal Address` and video-interview recording consent rules, handled multi-line `"State\nSelect a state"`, `"Years of experience GCP/AWS/ or Azure?"` (`2`), `"Which cloud AI platforms"`, and `"hardest thing"` / `"challenging technical"` essay prompts.

## [1.0.72] — 2027-01-01

Recruitee `/c/new` + `Send` button support, Breezy `href` entry navigation, `direct_apply_pass.py --queue` multi-queue CLI support, and additional screening Q&A rules.

- **Direct & Recruitee/Breezy Fixes** (`core/direct/generic.py`, `scripts/ops/direct_apply_pass.py`):
  - Added `button:text-is("Send")` and `button[type="submit"]:has-text("Send")` to `_SUBMIT_SELECTORS`, normalized `recruitee.com/o/...` job pages to `/c/new` (preserving query params), and navigated `href`-backed Breezy/Apply entry CTAs directly.
  - Updated `direct_apply_pass.py --queue` to accept `nargs="+"` so multi-queue invocations (`browser.jsonl`, `portal_hiringcafe.jsonl`, `remote_direct_employer.jsonl`) execute cleanly while skipping non-existent optional files.
- **Screening Q&A Additions** (`core/common/form_filler.py`, `tests/test_audit_fixes_v1066.py`):
  - Added verified handlers for public cloud experience (`Yes`), Japanese/Korean JLPT proficiency (`No`), concurrent competing offers (`No`), and intended work location (`Pune, Maharashtra, India`).

## [1.0.71] — 2027-01-01

Eliminated O(N*M) intervention lookup startup bottleneck (~54s -> <10ms) and dead-worker tab admission leaks.

- **O(1) Pending Intervention Indexing** (`core/common/human_intervention.py`, `scripts/run.py`):
  - Added `pending_url_matcher()` to snapshot active `logs/interventions/*.json` once per `run_ats()` startup rather than re-reading hundreds of JSON files per queued job (~5,000x faster ATS worker launch).
- **Orphaned Tab Admission Fix** (`core/browser/tab_manager.py`, `tests/test_audit_fixes_v1066.py`):
  - Excluded `ACTIVE` registry entries with an expired/dead `owner_pid` from `_admit()` slot counts so crashed or restarted workers cannot starve live tabs.

## [1.0.70] — 2027-01-01

SmartRecruiters non-blocking custom web-component cancel clicks across multi-entry forms.

- **SmartRecruiters Web-Component Fix** (`core/platforms/ats/smartrecruiters.py`, `tests/test_audit_fixes_v1066.py`):
  - Replaced blocking `cb.click()` on `<oc-button>` cancel controls with bounded inner `<button>` JS `.click()` across all visible auto-parsed experience/education entries so multi-entry forms no longer stall before clicking `Next`.

## [1.0.69] — 2027-01-01

Atomic hardlink claim files, Chrome CDP cold-start timeout, BambooHR placeholder filtering, and semantic iframe guard.

- **Atomic Claims & Chrome CDP Launch** (`core/common/company_guard.py`, `core/common/browser.py`):
  - Eliminated the 0-byte window between `os.open` and `os.write` in `claim_company` by writing full JSON to a PID temp file and claiming via POSIX `os.link`.
  - Raised cold-boot Chrome CDP readiness wait in `ensure_chrome_open` (`12.0s -> 30.0s`) so restarts expose port `9222` cleanly without false timeouts.
- **Form Placeholder & Semantic Iframe Safety** (`core/common/form_filler.py`, `core/forms/assist.py`, `tests/test_audit_fixes_v1066.py`):
  - Filtered leading dashes/spaces before `Select`/`Choose` (`"–Select–"`, `"--Select--"`) in `_fallback_option_text`.
  - Guarded `assist.element_for` with `window === window.top` so iframe controls cannot collide with top-level semantic snapshot indices.

## [1.0.68] — 2026-12-31

- Publish separate historical and candidate activity totals, with overlap and unknown outcomes.
- Connect Careers enquiries to the operator inbox and remove sample dashboard data.
- Respect pauses during manual resume, preserve uncertain browser tabs, and distinguish pre-submit verification from uncertain outcomes.
- Correct GitHub field detection and avoid inventing full graduation dates from years.

## [1.0.67] — 2026-12-31

Candidate cooldown isolation, TabManager terminal sweep fix, HITL command safety, form snapshot/resolver repairs, and NaukriGulf role filtering.

- **TabManager, HITL & Cooldown Isolation** (`core/browser/tab_manager.py`, `core/common/human_intervention.py`, `core/common/rate_limits.py`, `core/common/logger.py`, `scripts/run.py`):
  - Restricted `TabManager.watchdog_sweep(skip_live_owners=True)` so `COMPLETED`/`FAILED` terminal tabs are never protected solely by `owner_pid`, and required non-empty `owner`.
  - Fixed `human_intervention.apply_command` with word-boundary matching and `_RESOLVE_WORDS` precedence so `"done Close.io"` resolves instead of closing the tab, prioritized `unknown_question` before `"challenge"` in `_REASON_ISSUE_MAP`, and matched `*_validation`.
  - Scoped `platform_limits.json` per candidate via `log_application(..., csv_path=...)` and added `locked_path` around `rate_limits.record_limit`; released `company_guard` when `TargetClosedError` interrupts `run_ats`.
- **Forms, Resolver & Platform Drivers** (`core/common/answers.py`, `core/direct/resolver.py`, `core/forms/snapshot.py`, `core/platforms/mygreenhouse/driver.py`, `core/platforms/ziprecruiter/driver.py`, `scripts/tools/discover_naukrigulf.py`, `tests/test_audit_fixes_v1066.py`):
  - Removed generic `\bmeet this requirement\b` match from English fluency rule and added `locked_path` in `answers.record_unknown`.
  - Stopped `CareerCache` Case C from matching arbitrary titles when `listing_title` is empty, and fixed `snapshot.py` `has_value` for unchecked radio buttons (`!!el.checked`).
  - Changed MyGreenhouse email-verification gate to return `submission_unknown`, tightened ZipRecruiter `span:text-is("Applied")` and job ID extraction, and filtered non-engineering academic/translation titles in `discover_naukrigulf.py`.

## [1.0.66] — 2026-12-31

Repository-wide audit remediation: 25+ reliability, isolation, speed, and routing fixes across engine, ATS drivers, direct career, portals, and orchestration.

- **Core Profile, Q&A & Verification** (`core/profile/payload.py`, `gate.py`, `adapters.py`, `core/common/form_filler.py`, `company_guard.py`, `failure_taxonomy.py`, `retry_policy.py`, `queue_state.py`, `core/verification/reservations.py`, `core/forms/classifier.py`, `core/candidates/discovery_store.py`):
  - Fixed `_is_legacy_owner` when `CandidateContext` injects `resumesDir` + `isOwner=True`, honored `willingToRelocate`, fixed `resolve_resume` `raw_profile` fallback, and stopped `ensure_platform_profile` from stamping fingerprints on skipped/dry-run/error passes.
  - Added cross-process `locked_path` file locking in `profile/gate.py` and `queue_state.py`.
  - Removed `"gh_src"` from `company_guard._REQ_PARAMS` and ignored `my.greenhouse.io`/`view_job`/`/j/`/`oneclick-ui` non-company URL slugs in `company_identifiers`.
  - Fixed inverted `"no"` match against `"Yes, I require sponsorship"` in `_option_matches`, escaped IDs with `CSS.escape` in `_EMPTY_REQUIRED_JS` & radio lookup, guarded radio parent text fallbacks, and eliminated ~1.4s wasted `ArrowDown` polling on plain text inputs.
  - Allowed `RESERVED`/`FORM_OPENED`/`FORM_COMPLETED` -> `DUPLICATE` and `EXPIRED` transitions in `reservations.py`; removed `"blocked"` from post-submit `ambiguous_submission` shortcut in `failure_taxonomy.py`; normalized `retry_policy.py` for `unanswered_required_question`; split camelCase/snake_case before `_RULES` in `classifier.py`; fixed `_matches_role_term` so `"ai"`/`"ml"` tokens are never dropped.
- **ATS Drivers, Direct Career & Portals** (`greenhouse.py`, `ashby.py`, `lever.py`, `workable.py`, `smartrecruiters.py`, `teamtailor.py`, `human_gate.py`, `human_resume.py`, `overflow.py`, `core/direct/generic.py`, `engine.py`, `indeed/driver.py`, `portal_handoff.py`, `aggregator/driver.py`, `builtin/driver.py`, `dice/driver.py`, `naukrigulf/driver.py`):
  - Removed `"Apply now"` and `"Apply for this job"` entry CTAs from `direct/generic.py:_SUBMIT_SELECTORS`, honored `paused_before_submit`, and treated submit click exceptions & post-submit CAPTCHAs safely (`submission_unknown` / `blocked`).
  - Normalized `mygreenhouse` -> `greenhouse` in `overflow.py` & `direct/engine.py`; prevented `human_gate` from re-clicking Submit on `uncertain_submission` resolved by owner; added Workable/SmartRecruiters/Teamtailor configs to `human_resume.py`.
  - Preserved query/fragment parameters when appending `/apply` / `/application` (`ashby.py`, `lever.py`, `workable.py`); cleaned phones across classic Greenhouse prefill & skipped blind `.first` upload override; preserved already-filled Ashby city; passed job title to SmartRecruiters resume selector & checked disabled Next buttons; escaped CSS IDs in Teamtailor.
  - Fixed `indeed/driver.py` 4s dead sleep on non-handoff steps, relative `urljoin`, `modal_incomplete_before_submit`, and `span:text-is("Applied")` false positives; fixed `aggregator/driver.py` query-param job IDs (`jk`, `jobListingId`); captured new popup tabs in `portal_handoff.py`, `builtin/driver.py`, and `dice/driver.py`; fixed `naukrigulf` `401/403` auth detection.
- **Orchestration & Runners** (`core/browser/tab_manager.py`, `core/orchestration/supervisor.py`, `core/runner/workers.py`, `scripts/run.py`, `scripts/ops/direct_apply_pass.py`, `tests/test_audit_fixes_v1066.py`):
  - Fixed `TabManager` CDP close fallback when Playwright `_close_page_object` returns `False` and `list(self._pages)` iteration during `shutdown()`.
  - Fixed `Supervisor` `_started_at` init, `self.root`-relative `config_path`, `resolve_cdp_port()`, `"supervise.py"` duplicate detection, and `per_origin_submission_concurrency == 1`.
  - Fixed `NameError` (`candidate_id -> ctx.candidate_id`) in `_run_hiringcafe`, mis-indented `throttle.record_apply()` in `run_ats`, `indeed_regions` dict support, `run_wellfound` candidate overflow queue routing, `--config` forwarding to `run_simplyhired_batch`, multi-platform CLI flag propagation, and `direct_apply_pass.py` default config & candidate queue path.

## [1.0.65] — 2026-12-31

Recruitee upload & multi-option combobox fixes, expanded React-Select listbox lookup, and permanent Arbeitnow/ATS redirect discovery.

- **Form filler fixes** (`core/common/form_filler.py`, `tests/test_remote_boards_scraper.py`):
  - Skipped unrendered Angular/template (`{{...}}`) and `covershot`/`cover` auxiliary file inputs (evaluating `textContent` alongside `innerText`), and avoided aborting forms as `resume_upload_failed` when an optional secondary file input fails after the resume is already attached.
  - Expanded `_commit_dropdown_choice` option scan slice (`[:30] -> [:300]`) with an `ArrowDown` open fallback for long year/country dropdowns (`End date year*`).
  - Normalized `_menu_options` `cb_id` matching so React-Select comboboxes without a `-input` suffix (`#react-select-<id>-listbox`) resolve reliably.
- **Permanent Remote Board Discovery Upgrade** (`scripts/scrape/scrape_remote_boards.py`, `tests/test_remote_boards_scraper.py`):
  - Added `fetch_arbeitnow` public API ingestion and `resolve_ats_destination` redirect/anchor resolution alongside Remotive and Himalayas.
  - Expanded overflow ATS forwarding (`ROUTABLE_ATS`) to include `recruitee`, `teamtailor`, `smartrecruiters`, and `jazzhr` in addition to Greenhouse, Lever, Ashby, and Workable.

## [1.0.64] — 2026-12-31

Tab watchdog safety, CDP retry resilience, RemoteOK/Breezy/BambooHR routing, and expanded verified Q&A rules.

- **Watchdog & Supervisor CDP resilience** (`core/browser/tab_manager.py`, `core/orchestration/supervisor.py`):
  - Raised `blank_tab_timeout_seconds` default (`15s -> 60s`), preserved `TabState.BLANK` for live `owner_pid` workers during slow page navigations, and added `skip_live_owners` coverage in `tests/test_tab_manager.py`.
  - Added 3x CDP probe retries (`timeout=3.0s`) before declaring Chrome CDP down, preventing false-positive mid-run browser relaunches.
- **Direct Career & Remote Boards** (`core/direct/generic.py`, `scripts/ops/direct_apply_pass.py`):
  - Detected Breezy HR (`/p/` -> root) and BambooHR (`/careers/id` -> `/careers`) silent expired-job redirects as `expired_posting`.
  - Expanded `_REMOTE_BOARD_DOMAINS` (`arbeitnow.co.uk`, `workingnomads.co`, `nodesk.co`, `justremote.co`, `weworkremotely.com`, `dailyremote.com`, `remoterocketship.com`, `jobspresso.co`), added `urljoin` redirect resolution for relative Apply links (e.g. RemoteOK `/l/<id>`), and enabled `--retry-skipped` replay on `board_apply_stayed_on_portal` / `board_no_apply_button`.
- **Verified Q&A coverage** (`core/common/form_filler.py`, `tests/test_mass_apply_answers.py`):
  - Added verified handlers for university/college, undergraduate GPA (preserving decimal `8.5` on numeric fields), graduation date (preserving ISO `YYYY-MM-DD` on date inputs), residence country dropdowns, monthly USD salary (`3000`), compensation targeting (`$120,000 USD`), US East Coast / German / Dutch / permit (`No`), Massachusetts Notification (`Yes`), backend/API ownership, customer-facing pre-sales, AI agent builds, technical troubleshooting, and LLM deployment diagnostics.

## [1.0.63] — 2026-12-31

Platform reliability upgrades, ATS form-filler repairs, reservation locking fix, and test suite hardening.

- **Form filler & Ashby/Breezy fixes** (`core/common/form_filler.py`, `core/platforms/ats/ashby.py`):
  - Fixed Ashby custom radio-group selector (`.ashby-application-form-field-entry`, `[class*="_fieldEntry"]`) with checked-state label/parent click fallback so screening & consent radios commit reliably.
  - Added EEO/consent/location recognizers (`"true, complete"`, `"reflects my own experience"`, `"trust is one of"`, `"Data Protection Notice"`, `"Please double-check all the information"`, `"identify your sex"`, `"identify your race"`, `"days onsite"`/`"days on-site"`, `"Outside US (<country>)"` matching `"Outside of the U.S. & Canada"` / `"International"`, and `react-datepicker` start-date entry), and fixed `'india' in 'indiana'` substring false positive.
  - Fixed Breezy HR multi-control container label leakage and Ashby `_select_known_city` multi-variant acceptance (`>= 1` match) plus bumped Ashby confirmation polling (`10 -> 14`).
- **SmartRecruiters, MyGreenhouse, Direct & Portal fixes** (`core/platforms/ats/smartrecruiters.py`, `core/platforms/mygreenhouse/driver.py`, `core/direct/generic.py`, `core/platforms/portal_handoff.py`, `scripts/ops/direct_apply_pass.py`, `core/runner/workers.py`):
  - Added direct CTA `href` navigation (`oneclick-ui` / `smartr.me`) and 8s hydration wait in SmartRecruiters.
  - Added SPA hydration waits, `"Apply for This Job"` / `"Apply Manually"` entry controls, and embedded ATS `<iframe>` extraction (`_EMBEDDED_ATS_FRAME_HINTS`) in `core/direct/generic.py`.
  - Added remote-board external Apply extraction (`_REMOTE_BOARD_DOMAINS`), `overflow` recording, and closed-browser halt guards in `scripts/ops/direct_apply_pass.py`; added expanded SimplyHired CTA selectors in `core/platforms/portal_handoff.py`.
  - Prevented calling `page.wait_for_timeout` on closed Playwright pages in `mygreenhouse/driver.py` and `core/runner/workers.py`.
- **Browser CDP & Reservation SQLite hardening** (`core/common/browser.py`, `core/verification/reservations.py`, `tests/`):
  - Protected human-intervention tabs during non-warm tab sweeps, added `skip_live_owners=True` admission sweep guard, 0-page Chrome CDP recovery (`PUT /json/new?about:blank`), and `ps` timeout bump (`2s -> 5s` + retry).
  - Moved SQLite `WAL` mode + schema initialization into lock-guarded `_ensure_initialized()` in `ReservationStore` to eliminate lock contention.
  - Verified full suite (`1,243` tests passing, `0` failures/errors) including new tests for embedded ATS iframes, `Outside US` matching, Ashby consent rules, and remote board domain routing.

## [1.0.62] — 2026-12-30

Phase 8 production entry-point hardening, simulation accounting reconciliation, and historical
alias recovery.

- **Entry-point gating** (`scripts/tools/portal_batch.py`, `scripts/ops/direct_apply_pass.py`):
  wired `live_gate.allowlist_blocks`, `CandidateContext.can_submit(..., global_root=ROOT)`,
  `live_gate.live_gate`, and `pre_dispatch_gate` across both runners. Added
  `tests/test_entry_point_gates.py` (10 tests; 29/29 portal/gate suite green).
- **Historical alias recovery** (`core/knowledge/resolver.py`): added `employment.current_title`
  (`Title*`), `employment.current_company`, and `date can you join` aliases, and wired
  `_SAFE_ALIAS_RULES` into `lookup_via_taxonomy()` for non-sensitive verified/derived facts only.
- **Reconciled 500-scenario simulation accounting**: fixed double-count of `80` missing-city checks
  (`MK-0004`/`MK-0005` × 40) from Phase 7 (`2,590 + 80 = 2,670`). Reconciled `2,590 = 1,639 + 340 + 611 + 0`.

## [1.0.61] — 2026-12-30

Phase 7 legacy entry-point retirement, answer provenance hardening, real question mining, and
500-scenario offline simulation.

- **Retired legacy `scripts/tools/portal_submit.py`**: removed broken `smartapply_walk` import,
  refuses execution with exit code 2 directing operators to `scripts/run.py --candidate <ID>`.
  Added `tests/test_portal_submit_retired.py` (4/4 passing) and `is_paused()` guard to
  `scripts/tools/portal_single_test.py`.
- **Honest answer provenance** (`core/knowledge/resolver.py`): separated `provenance_source`,
  `approval_status`, `match_method`, `match_confidence`, and `autofill_permission`; exact string
  match in legacy `answers.json` no longer implies `candidate_approved=True`.
- **Privacy exclusions** (`.gitignore` in `mk-autoapply-core` and `mk-handler-pilot`): ignored
  `knowledge/answers.json`, `knowledge/profile.json`, `*.pdf`, `authorization.json`, `PAUSE`,
  `browser_data/`, and `*.sqlite*` (`13/13` sensitive paths verified ignored).

## [1.0.60] — 2026-12-30

Phase 6 owner-attested authorization, sidecar skill/story resolver, guarded fuzzy matching, and
strict accounting reconciliation.

- **Owner-attested authorization** (`core/candidates/context.py`, `core/candidates/storage.py`,
  `scripts/ops/pilot_roster.py`): added `HARD_BLOCK_STATUSES`, `VALID_AUTH_MODES`, revocation
  precedence across DB and file, `ownerAttestation` validation, and `tests/test_owner_attested_auth.py`.
- **Knowledge resolver hardening** (`core/knowledge/resolver.py`): added `CandidateKnowledgeBundle`
  sidecar loading (normalizing all 4 skill schemas including `skillsFromTeamPortfolio`), skill/story
  evidence matching, entity-guarded fuzzy matching, placeholder non-shadowing, `CONFLICTING`
  detection, `OPTIONAL_UNANSWERED` for all optional items, `location.full_location` city guard, and
  `reconciliation_ok` invariants (rebuilt all 5 catalogs: `276 → 570 / 3,850` usable answers).

## [1.0.59] — 2026-12-30

Phase 5 answer intelligence recovery, taxonomy integration, and full Chromium fixture verification.

- **Upgraded 7-level candidate-isolated resolver** (`core/knowledge/resolver.py`): added explicit
  discriminating-token alias rules (`_SAFE_ALIAS_RULES`) for sensitive work-auth/compensation/EEO/
  availability/location questions (without unsafe blind fuzzy matching), alt-phrasing fuzzy
  matching for non-sensitive questions, `GROUNDED_GENERATED` descriptive summaries derived strictly
  from verified profile facts, and explicit `dependency_type` classification on every unresolved
  record.
- **Application-engine integration** (`core/common/answers.py`, `core/common/form_filler.py`):
  `lookup(..., profile=...)` now falls back to `lookup_via_taxonomy()` strictly when `answers.json`
  misses and `profile` is explicitly passed (non-sensitive, non-contextual verified/derived facts
  only; zero global candidate state).
- **Tests**: expanded `tests/test_question_taxonomy.py` (alias recovery, false-positive guard,
  `answers.py::lookup` integration, candidate isolation). Verified `48/48` isolated Chromium browser
  fixture tests (`MK_BROWSER_TESTS=1`).

## [1.0.58] — 2026-12-30

Stabilization, candidate isolation, shared question taxonomy, and static-analysis release.

- **Non-owner geography & work-auth isolation** (`core/common/form_filler.py`): added
  `_is_legacy_owner_profile()`, made `_guess_binary_answer(question, profile)` profile-derived
  (returns `None` when missing), scoped owner region fallback tokens (`india/pune/maharashtra/
  bengaluru/bangalore/hyderabad`) strictly to legacy owner, and refused `non_ph[0]` fallthrough
  on unmatched non-owner location prompts. Includes descriptive work-auth prompt fix
  (`tests/test_describe_work_auth_answer.py`).
- **Scheduler / throttle cap alignment** (`core/runner/workers.py`, `core/candidates/context.py`):
  `build_throttles()` now resolves the most restrictive finite cap between `throttle.max_per_day`
  and per-platform `max_per_day` (explicit `0` only when platform has no finite cap; missing
  config never silently becomes unlimited). Added `linkedin` to `context.py` finite-cap loop.
- **Read-only diagnostics & lazy logger** (`core/diagnostics/doctor.py`,
  `core/orchestration/resources.py`, `core/common/logger.py`, `core/browser/profile_registry.py`,
  `core/candidates/storage.py`, `scripts/ops/pilot_roster.py`): `mk_doctor.py` no longer writes
  `logs/browser/resource_history.jsonl` or `logs/runner-YYYYMMDD.log` in cwd; `BrowserProfileRegistry`
  and `CandidateRegistry(..., create=False)` refuse to create empty fallback `registry.sqlite` DBs.
- **Direct-pass pause guard** (`scripts/ops/direct_apply_pass.py`): uses `is_paused()` instead of
  bare `stop_file.exists()`.
- **Relative resume resolution** (`core/common/resumes.py`): resolves relative `resumePath`
  against `Path(resumesDir).parent` when present.
- **Lightpanda hydration wait** (`core/automation/engines/cdp_engine.py`): `wait_for_ready()` now
  requires `current > 0` before counting stability, fixing the premature-exit race in
  `tests/test_lightweight_discovery_activation.py`.
- **Shared PII-free 770-question taxonomy** (`core/knowledge/question_taxonomy.json`,
  `core/knowledge/resolver.py`, `scripts/ops/build_question_taxonomy.py`): 25 categories, strict
  per-candidate isolation, honest classification, no private data.
- **Static analysis & hygiene** (`pyproject.toml`, `.gitignore`): added `[tool.mypy]` matching CI
  (`explicit_package_bases = true`, `ignore_missing_imports = true`) and `.pytest_cache/`.
- **Tests**: added `test_no_silent_empty_registry.py`, `test_doctor_is_read_only.py`,
  `test_phase3_fixes.py`, `test_question_taxonomy.py`, `test_describe_work_auth_answer.py`.

## [1.0.57] — 2026-12-30

- `core/common/eligibility.py`: restore the `_simple_phrase_hit` word-boundary helper (and its
  `_SIMPLE_NORM_RE` normaliser) used by the `MK_ELIGIBILITY_SIMPLE=1` simple-match path — the call
  site was committed in v1.0.56 without the helper (NameError). Tests:
  `tests/test_title_boundary_matching_20261230.py` ("IT Analyst" no longer matches "Credit
  Analyst"/"Audit Operations Lead").
- `core/platforms/ats/greenhouse.py`: reCAPTCHA v2 anchor iframe detection (`size=normal`,
  `title=reCAPTCHA`) and force/JS click fallback when the apply-panel trigger is obscured.

## [1.0.56] — 2026-12-30

- `scripts/run.py` (`run_ats`): a `blocked` result with a CAPTCHA reason (`captcha_challenge`) now
  marks the job completed in `QueueState`, so jobs behind a CAPTCHA are not retried every round
  (they cannot be automated and were stalling the run). Other blocked reasons stay retryable.

## [1.0.55] — 2026-12-30

Greenhouse adapter: handle Career/Contact-Form-7 "Easy apply" career sites (N-iX style) and
detect reCAPTCHA instead of mislabelling these jobs `form_not_ready`.

- `core/platforms/ats/greenhouse.py`: new `_reveal_apply_form` (clicks a `.form-toggler` / "Easy
  apply" style panel when the application form is collapsed), `_CF7_READY_SELECTORS` /
  `_visible_locator` readiness for CF7 panels (title/email/CV inputs, hidden `#attachCv` file
  input), and `_recaptcha_v2_challenge` detection. `apply_to_job` now returns
  `blocked/captcha_challenge` for visible reCAPTCHA v2 panels and re-checks readiness before
  submit, instead of looping on `form_not_ready`.
- Background: N-iX `/jobs/<id>?gh_jid=<id>` URLs redirect to a WordPress CF7 page with no
  Greenhouse markup; the previous Greenhouse-only readiness list could never match, so the same
  job was retried every run.
- Tests: `tests/test_greenhouse_nix_embed.py` + `tests/fixtures/greenhouse_nix_embed.html`
  (6 tests, real CF7 markup, offline lxml/cssselect harness, including the captcha path).

## [1.0.54] — 2026-12-30

Owner-requested quota opt-out: **no daily or weekly application limit**.

- `core/candidates/scheduler.py`: new `effective_limits(schedule, candidate)` — `daily_limit` or
  `weekly_limit` of `0` (or the string `unlimited`) means no cap; missing values keep the old
  defaults (25/day, 5x weekly). `evaluate_schedule_eligibility` skips each cap when 0, and the
  scheduler tick no longer bounds `--limit` / platform list when unlimited.
- `core/common/throttle.py`: `max_per_day` 0 (and `max_per_hour` 0) means unlimited; a positive
  value still blocks.
- `core/candidates/context.py`: `preferences.json daily_limit: 0` no longer clamps to
  `cap = max(1, ...)` (which would have become 1/day) — 0 now disables the throttle cap.
- `core/candidates/storage.py`: `upsert_schedule` accepts 0 (was clamped to >= 1).
- Hold controls, STOP/PAUSE, authorization and per-platform rate-limit cooldowns are unchanged.
- Tests: `tests/test_scheduler_unlimited_quota.py` (6 cases: unlimited eligibility past the old
  caps, positive still blocks, tick full limit, throttle unlimited/limited).

## [1.0.53] — 2026-12-30

Review follow-ups and documentation corrections. No behaviour change to hold controls or
submission outcomes beyond the redirect scope described below.

- **Same-site redirect scope** (`core/common/lifecycle.py`): a parent/subdomain hop
  (`jobs.acme.com` -> `acme.com`, in addition to `www.`/scheme hops) is no longer treated as
  cross-origin; a genuinely different host still resolves to `*_redirect_requires_review`.
- **Ashby country labels** (`core/platforms/ats/ashby.py`): common aliases (United States/US/USA,
  United Kingdom/UK, UAE) now match the option suffix instead of falling back to the city-only
  rule; the unique-city fallback remains for other mismatches.
- **Direct-pass hold binding** (`scripts/ops/direct_apply_pass.py`): exports
  `MK_CANDIDATE_STOP_FILE` so `paused_before_submit()` sees the candidate hold on that entry point.
- **`migrate_roots.py`**: restores both `/var` <-> `/private/var` path variants.
- **Docs**: README platform table corrected (Dice/Built In = implemented, untested; Lever/Ashby =
  differential confirmation; Wellfound gaps stated; dry-run return contract noted); README version
  text refreshed; `docs/PLATFORM_STATUS.md` Dice/BuiltIn class fixed; HiringCafe docstring no longer
  implies `get_job_details` is wired. New `docs/TESTING.md` documents every skip gate.
- **Tests**: subdomain same-site, Ashby country alias, release-claim arguments, ledger CSV header
  contract, click-interrupted reason — 1,075 tests (31 skipped: optional browser/engine gates).
## [1.0.52] — 2026-12-30

Recovery release — static analysis clean, hold controls centralized and re-checked at
every irreversible step, ambiguous submission evidence no longer promoted. No live
campaign was run.

- **Static analysis**: all 77 ruff findings (`F401`,`F841`,`E401`,`E702`,`E741`) fixed;
  `ruff check core scripts tests --select F401,F841,E401,E702,E741` passes, mypy
  (258 files) passes, `pip-audit` reports no known vulnerabilities.
- **Hold controls** (`core/common/pause.py`): one `is_paused()` / `marker_active()`
  contract reads `MK_PAUSE`, global `STOP`/`PAUSE` markers and the candidate stop file
  (`MK_CANDIDATE_STOP_FILE`), never caching a marker and failing closed on unreadable or
  dangling markers. `scripts/run.py` now uses it everywhere a bare `Path("STOP").exists()`
  was checked, re-checks before dispatch and before each apply, and releases the
  unattempted company claim on a mid-batch hold.
- **Scheduler** (`core/candidates/scheduler.py`): an unknown candidate id is reported as
  `unknown_candidate` instead of raising; the candidate stop file is checked before the
  executor call and before each worker subprocess; window counting parses full ISO
  timestamps with offsets and converts to local time.
- **Scheduler dispatch hold + lifecycle**: `paused_before_submit()` re-checks the hold
  after filling, scrolling and baseline capture in every platform driver that submits.
- **Submission evidence** (`core/common/lifecycle.py`): `receipt_blocker()` demotes
  duplicate-application wording, closed/filled posting text and network-interruption text
  to `submission_unknown`; a cross-origin redirect resolves to
  `*_redirect_requires_review`; confirmation path matching uses suffix semantics; a visible
  validation error alongside confirmation wording resolves to
  `*_conflicting_validation`. Ambiguous outcomes are never auto-replayed.
- **Runner modularization**: direct-apply outcome recording extracted to
  `core/common/outcome_log.py`; `scripts/run.py` is 1444 lines (budget < 1450).
- **Dashboard**: `/api/overview` sync is abortable and validates the payload, falling back
  to the static snapshot on error.
- **Tests**: new `test_pause_recovery.py`, `test_scheduler_dispatch_hold.py`,
  `test_ats_receipt_safety.py`, `test_ledger_version.py`; the lease-heartbeat test now waits
  on observed progress and joins the heartbeat thread instead of sleeping a fixed span.
- **Review follow-ups**: a `www.`/scheme hop on the same host is no longer treated as a
  cross-origin redirect (a different host still resolves to `*_redirect_requires_review`);
  Ashby accepts a unique city match when the profile country label does not textually match
  the option (`"United States"` vs `"Portland, Oregon, USA"`) and still refuses remote/ambiguous
  cities; Ashby confirmation again accepts route suffixes (`...-submitted`, `/thank-you`);
  the dashboard keeps the last good live data and shows `STALE` when a refresh fails instead
  of discarding it; remaining pre-existing ruff findings cleared (default rule set clean).
- **Linux/CI parity**: `process_manager` reads a PID's command line via psutil, else
  `/proc/<pid>/cmdline`, else `ps -o command=` and treats an unreadable command line as
  unverifiable (never signals); liveness detection is zombie-aware without psutil.
  `psutil==7.1.3` is now a declared runtime dependency and `scrapling==0.5.4` a dev
  dependency (the discovery-provider tests require it); the sibling-repo Gmail
  isolation test skips with a reason when `gmail_handler` is not installed.
- **Verification**: full suite 1,073 tests, 30 skipped, 0 failures (also in a clean CI-like
  venv); Playwright browser integration (`MK_BROWSER_TESTS=1`, 21 tests) OK; website
  lint/audit/build OK.

## [1.0.51] — 2026-12-29

Per-candidate ATS run lock: two candidates can now apply concurrently in the bounded
browser-slot pool, plus repository hygiene.

- **Per-candidate ATS lock** (`core/common/locks.py`): new `ats_lock_path(ats_family, candidate_id)`
  → `.ats_run_<CANDIDATE>_<family>.lock` (falls back to `.ats_run_<family>.lock` / `.ats_run.lock`).
  `scripts/run.py` passes `candidate_id=ctx.candidate_id` into `run_ats()`, so the previous
  *host-wide* family lock no longer serialises different candidates. Verified live: the slot
  pool reported `active=2` with MK-0003 and MK-0002 running at the same time.
- **Tests** (`tests/test_ats_lock.py`): lock path is per-candidate, families/defaults still
  resolve. `tests.test_ats_lock` + `tests.test_orchestration` + `tests.test_v1028_upgrades` → 31 OK.
- **Repo hygiene**: `.gitignore` covers `.ats_run*.lock`; runtime scratch (`logs/*`, `queue/*`,
  caches, `web`/`careers-web` dist) cleared from the working tree.
- **Full suite**: 1,050 tests, 26 skipped; one pre-existing timing-sensitive failure
  (`test_tab_lifecycle_p0.LeaseHeartbeatTests.test_heartbeat_keeps_refreshing_and_stops`) that
  passes in isolation (21 tests OK) under load — same flake as in 1.0.49.

## [1.0.50] — 2026-12-29

Answer-resolver correctness, ghost-tab reconciliation and a human login-window helper,
from the first sustained multi-candidate live run.

- **City fields are never answered with a country** (`core/common/form_filler.py`): when
  the profile has no `city`, a `City` / `City*` / `Location (City)` question is now left
  unanswered (skipped) instead of receiving `"India"`; bare `Location` / `Current location`
  are only answered when a city exists. Regression `tests/test_city_never_country_20261228.py`.
- **Why-this-company answer intents** (`core/common/answers.py`): a bare one-token
  `Why <Company>?` (e.g. "Why OpenRouter?") and the phrasings `why would you like to work
  with us`, `why do you want to work with us`, `what excites you about <X>` now map to the
  candidate's approved why-this-company essay. Exclusion list keeps "why are you leaving",
  "why relocate", "why salary" etc. unmatched. Tests `tests/test_answer_intents_20261228.py`.
- **Ghost-tab reconciliation** (`scripts/ops/candidate_pool_runner.py`): between batches the
  tidy step now closes registry records whose CDP target no longer exists (Chrome restart,
  page closed via CDP, crash) — they permanently consumed the per-candidate tab budget and
  made every later run fail with `tab limit reached`. `submission_pending` rows are never
  touched; the record keeps URL and timestamps. Tidy result now reports `ghosts`.
- **`browser_ops.py launch --login-window`**: opens the candidate's own Chrome on the Google
  sign-in page for a human mailbox repair; hard-block findings still refuse the launch,
  `assert_safe` is relaxed only for that window, and the registry task is marked
  `awaiting_human_login`.
- **Test hermeticity**: `tests/test_remediation_v1027.py` pins `MK_TAB_STATE_ROOT` to a temp
  dir so the tab-limit assertion no longer inherits the cwd `logs/browser/tabs.json` left by
  real runs (was failing with `limit_regular_per_candidate_3`).
- **Live run evidence (28 Dec)**: MK-0003 live `--send` batches — 23/30 daily submissions
  (10 during 19:44–20:31), 14 `submission_unknown` rows left pending review with no
  evidence (never retried); queues saturated for all four candidates; MK-0002 live blocked
  on `browser_account_mismatch`.
- **No changes** in MK Gmail Handler this release.

## [1.0.49] — 2026-12-28

Multi-candidate browser isolation, identity verification and bounded concurrency
(browser-upgrade pass; live operation stays limited to gate-passing candidates).

- **Authoritative browser profile registry** (`core/browser/profile_registry.py`):
  `browser_profiles` table in `registry.sqlite` (unique `cdp_port`,
  unique `user_data_directory`) + `BrowserProfileRegistry` (`sync`, `refresh_runtime`,
  `record_identity`, `validate_all`, `acquire_execution_lock`), `ps -axww` parser,
  process-tree memory (`tree_memory_mb`), loopback-only CDP probes. Validation
  findings: `duplicate_port`, `duplicate_user_data_dir`, `non_owner_default_port`,
  `user_data_symlink`, `user_data_dir_missing`, `cdp_owned_by_other_profile`,
  `pid_process_mismatch`, `account_mismatch`, `shared_authenticated_account`, `suspended`
  (block) and `pid_stale` / `browser_not_running` / `identity_unverified` (warn).
- **Session readiness matrix** (`core/browser/session_matrix.py`): ten statuses
  (PROFILE_MISSING … BLOCKED); opens a disposable tab, reads the Gmail account identity
  from the page, closes it, never leaves a Chrome with zero page targets; persists
  `logs/browser/session_matrix.json` and records identity into the registry.
- **Fail-closed port guards** (`core/common/browser.py`): `resolve_cdp_port()` raises for
  non-owner candidates instead of falling back to 9222; `ensure_chrome_open()` refuses a
  candidate profile directory on the owner port.
- **Live dispatch gate** (`core/candidates/live_gate.py`): pre-dispatch gates moved out of
  `scripts/run.py` (now 1438 lines, under the 1450-line test cap) plus new identity and
  profile-readiness gates: `--send` returns rc 2 with
  `browser_account_mismatch:<addr>` / `candidate_profile_incomplete:<facts>`.
- **Resource modes + slot pool** (`core/orchestration/browser_pool.py`): ECONOMY /
  BALANCED (default) / MAXIMUM with pressure states NORMAL/ELEVATED/HIGH/CRITICAL,
  escalation-immediate + 120 s de-escalation cooldown, durable `O_EXCL` slot leases,
  stale-lease reclaim, one slot per candidate, fair ordering by last grant.
- **Operator CLI** (`scripts/ops/browser_ops.py`): profiles, validate, sessions,
  auth-check, memory, tabs, mode, pool, launch/stop/suspend/resume, pause/unpause,
  stop-all, readiness, health, queue, stats, benchmark — all ownership-verified.
- **Slot-managed runner** (`scripts/ops/candidate_pool_runner.py`): gates → slot →
  execution lock → TabManager-only tab reclaim → `scripts/run.py` with timeout → release.
- **Browser runtime benchmark** (`core/browser/bench_runtime.py`): real measurements on
  disposable profiles — Chrome CDP startup 0.56 s median / 1.09 GB idle tree (14 procs) /
  1.33 GB with 3 tabs; headless CDP 0.59 s / 0.95 GB; Playwright persistent 1.14 s /
  0.63 GB / session restoration ✅; ephemeral Chromium 0.46 s; WebKit 0.97 s; Firefox not
  runnable on this install.
- **Tests**: `tests/test_browser_isolation_20261228.py` (25) and
  `tests/test_browser_pool_20261228.py` (14) — 39 OK.
- **Docs / reports**: `docs/BROWSER-ISOLATION-REGISTRY.md`;
  `scripts/ops/browser_upgrade_report.py` writes the operational reports to
  `~/Downloads/MK-Hermes/Browser-Upgrade/`.
- **Live findings recorded**: MK-0002's profile 9223 is signed into
  another person's mailbox (ACCOUNT_MISMATCH → live gate blocked); MK-0004/MK-0005 are draft
  profiles (readiness gate blocked); the ad-hoc loop's `tidy_tabs.py` called
  `browser.close()` on CDP and killed candidate Chromes (replaced by the pool runner).

## [1.0.48] — 2026-12-28

Five-candidate pilot preparation: draft workspaces, evidence-tagged profiles, pilot roster
console, scheduler crash recovery and a five-candidate scheduling simulation. Nothing activated
(STOP files intact, no logins, no applications, no emails).

- **Pilot roster tool** (`scripts/ops/pilot_roster.py`): aggregates the canonical registry, the
  legacy owner root and `<data-dir>/pilot/{email_routing,outcomes,pending_questions,portal_inventory_notes}.json`
  into `<data-dir>/pilot/roster.json` — completeness (14 checks), resume status, authorization,
  applications, outcomes, portal inventory (evidence-classified), missing-information questions.
- **Private console roster page** (`/roster` + `/api/roster` in `scripts/web/web_server.py`):
  Golden Glass-style read-only view of the five candidates; auth-protected (session cookie /
  bearer token), `noindex`, no public exposure; login page restyled to the same palette.
- **Five-candidate simulation** (`scripts/ops/pilot_simulate.py`): five synthetic candidates in a
  throwaway root, dry-run schedules, fake executor — verifies isolation (CDP port 9223–9227,
  workspaces/browser/queue/evidence dirs), LRU fairness, independent STOP, pause isolation, daily
  cap, crash recovery and the registry tick lock; 0 browser processes; ~46 MB peak RSS.
- **Scheduler crash recovery** (`core/candidates/scheduler.py`): an executor exception or a runner
  spawn `OSError` now records `runner_error`/`runner_spawn_error` for that candidate and lets the
  tick continue with the remaining candidates (previously the whole tick aborted).
- **Draft workspaces** `MK-0004` (Shaikh Sufiyan) and `MK-0005` (MD Asadullah) created in
  `~/mk-autoapply-data` with `authorization_status=pending`, `liveApplyAllowed=false`, schedule
  disabled (dry_run, cap 20), evidence-tagged profile (`profileEvidence[]`), no candidate email
  (proposed operator mailbox kept as inactive routing proposal), `reports/DRAFT-READINESS.md`.
- **Data-root consolidation (reversible)**: empty `<repo-parent>/mk-autoapply-data` backed up to
  `mk-autoapply-data.empty-20261228` and replaced by a symlink to `~/mk-autoapply-data`, so the
  default CLI now sees MK-0002…MK-0005 (previously listed nothing).
- **Docs**: `docs/PILOT-5-EMAIL-ISOLATION.md` (routing table, isolation rules, migration path).
- **Tests**: `tests/test_pilot_five_20261228.py` (6 tests: roster, crash recovery, simulation,
  console auth).

## [1.0.47] — 2026-12-28

Careers by Musharraf — production registration activation (Phase 2). Public website
registration now persists to durable cloud storage, has a private operator inbox, and
imports into local candidate workspaces. Live automation remains STOPped.

- **Production intake API** (`careers-web/api/intake/{index,health}.js`,
  `careers-web/server/lib/`): `GET /api/intake/health`, `POST /api/intake` on Vercel
  Functions. Validation mirrors the local intake server (email, phone, consent, years,
  work arrangement, résumé type/size/magic bytes). Idempotent via `submission_id` and
  normalised-email markers written with `allowOverwrite:false`; duplicates return 409 with
  the original reference. 20/h per-IP rate limit, request correlation ids, structured
  privacy-safe logs. Storage failure returns 503 and never reports success.
- **Direct-to-private-storage uploads** (`POST /api/intake {action:"upload-url"}`): short-lived
  presigned PUT for résumés above the 2.5 MB inline limit (up to 5 MB — Vercel's 4.5 MB body
  cap makes 5 MB base64 impossible inline). Uploaded objects are re-verified server-side
  (existence, size, content type, PDF/DOCX magic bytes) before a registration is accepted.
  The web form uses the direct path with upload progress and falls back to base64 for small files.
- **Durable store** (`server/lib/blobstore.js`): private Vercel Blob store `mk-careers-intake`
  (access: private) — records, private résumés, index markers, outcomes. Fresh reads
  (`useCache:false`), `cacheControlMaxAge:0` for mutable JSON, ETag `ifMatch` optimistic
  concurrency with retry (fixes a lost-update observed in testing), truncated-history cap,
  orphan-upload cleanup, deletion helper.
- **Operator inbox** (`/ops`, `src/pages/Ops.jsx`, `api/operator.js`): token → HttpOnly
  session cookie (HMAC, 12 h; no token in URLs), nine status views, detail panel (all fields,
  consent version/time, résumé via 60-second presigned link), status changes with notes,
  quick actions (shortlist, request missing info, ready for import), import marking,
  manual outcome tracker (12 fields), history, deletion, `noindex` + no-store headers.
- **Remote fetch / import** (`scripts/ops/intake_remote.py`): outbound HTTPS only —
  `list`, `show`, `fetch` (stages record + résumé 0600; never forwards the operator token to
  the storage host), `mark --candidate MK-000X`. `candidates.py import-intake <record.json>`
  creates the workspace with `authorization_status=pending`, `liveApplyAllowed=false`,
  `schedule.enabled=false`, `mode=dry_run`, and is idempotent on `intakeRef`.
- **Confirmation email** (`server/lib/email.js`): Resend-ready transactional email (first
  name, reference, next steps, support contact, privacy link; no résumé attached). Without
  `RESEND_API_KEY`/`EMAIL_FROM` it records `email_confirmation.status="pending"` and the
  inbox shows it.
- **Support address verified**: `hello@careers.mkazi.live` does not exist (Google Workspace
  RCPT 550); the website now uses the deliverable `musharraf@mkazi.live` everywhere,
  configurable via `VITE_SUPPORT_EMAIL` / `CAREERS_SUPPORT_EMAIL`.
- **Prepared Supabase path**: `supabase/migrations/0001_candidate_intake.sql` (11 tables,
  RLS with no public policies, private `candidate-documents` bucket, retention helper) and
  `supabase/README.md` connection steps; adapter not written (no credentials available).
- **Docs**: `docs/CAREERS-PRODUCTION.md` (architecture, API contract, env vars, operator
  workflow, retention, costs, domain plan).
- **Tests**: `careers-web/server/tests/api.test.mjs` (12 node tests), `tests/test_intake_remote.py`
  (4), plus 26 live API checks and 12 browser checks run against `vercel dev` + the real
  private Blob store (synthetic candidates only).

## [1.0.46] — 2026-12-28

Conversion intelligence, answer provenance and durable application reservations
(master engineering upgrade wave 1–5; live runtime untouched, campaign still STOPped).

- **Failure taxonomy** (`core/common/failure_taxonomy.py`): one classification table for
  every ledger `(status, reason)` → bucket (legit exclusion / ineligible / policy dedupe /
  ambiguous submission / technical failure / routing gap / answer gap / external limit),
  recoverability tier, outcome vocabulary and owning engineering area. Ambiguous outcomes
  are never recoverable; expired domains are never retried.
- **Conversion analysis tool** (`scripts/ops/conversion_analysis.py`): dedupes `applications.csv`
  ledgers by `platform:job_id` (URL fallback), builds the funnel, ATS-provider mix from job
  URLs, per-platform/candidate/month breakdowns, top-50 cause ranking and a prioritized
  recovery backlog (markdown or `--json`). Measured 2026-12-28: 85,907 rows → 16,476 unique
  jobs → 4,920 attempted → 3,440 submitted, 1,389 unknown-submission, 3,228 recoverable.
- **Answer gap diagnostics** (`scripts/ops/answer_gap_diagnose.py`): runs the current resolver
  over historical gap labels (OK/MISS only, no answer values printed) — 32/40 top labels
  already resolve after the earlier rule waves.
- **Answer provenance + question intents** (`core/common/answer_provenance.py`,
  `scripts/ops/answer_provenance_report.py`): ~45 intent equivalence classes, salted-hash-only
  provenance manifest (candidate, intent, source, approval status, scope, confidence,
  profile version) and per-intent unlock estimates. Live MK-0001: 667 approved records,
  262 missing (protected EEO items), no safe intent gap left to fill.
- **Durable reservations** (`core/verification/reservations.py`,
  `scripts/ops/reservation_admin.py`): SQLite-WAL store keyed `(candidate_id, job_key)` with the
  14-state lifecycle, lease takeover for pre-submission rows only, post-submit rows never
  re-claimable, per-transition events, fail-open runner helpers. Enabled by
  `MK_APPLICATION_RESERVATIONS=1`; wired into `core/platforms/ats/overflow.apply_overflow_item`
  (claim → apply → finish, release on closed-target) and `reservation_held:` skips stay pending
  in `scripts/run.py`.
- **ZipRecruiter modal repair**: ARIA combobox fields are now repairable
  (`_zr_is_combobox_field` / `_zr_pick_combobox_option` — click, wait for listbox, type-to-filter
  fallback, `_option_matches` selection), modal field snapshot walks
  `aria-labelledby`/`fieldset > legend`/nearest block text, and unlabelled fields are named
  (`unanswered_required_question: field <name>`) instead of collapsing to the opaque
  `custom_modal_fields` (2,179 historical skips).
- **ATS overflow reliability**: a closed page/browser (`TargetClosedError`,
  `Target page … has been closed`) now propagates to the batch loop so the item stays pending,
  instead of being swallowed as a per-item `failed` row (~1,128 historical rows).
- Tests: +50 (10 ZipRecruiter combobox incl. a Playwright fixture gated by
  `MK_BROWSER_TESTS=1`, 14 taxonomy/conversion, 15 reservations incl. an 8-thread race,
  11 provenance). Full suite: 963 OK, 26 skipped.

## [1.0.45] — 2026-12-28

Post-v1.0.44 follow-ups: tab-registry growth bound (closed records pruned to the newest 200 in
`TabManager._load`) + tab/engine soak harness (`scripts/ops/soak_tabs.py` → `docs/bench/soak_tabs.json`:
200 registry cycles → 0 open tabs; 15 Lightpanda cycles → 0 orphans, RSS 37.6→37.6 MB); dynamic-question
qualification on a synthetic two-level conditional form (`tests/fixtures/forms/dynamic_questions.html`,
`scripts/ops/bench_dynamic_questions.py` → `docs/bench/dynamic_questions_qualification.json`: webkit and
playwright_chromium 11/11) → `dynamic_question_completion` verified (synthetic only); verified operations
9/13 in `docs/CHROME-INDEPENDENCE.md`; opt-in supervisor ↔ router gate
(`core/orchestration/engine_routing.py`, `MK_SUPERVISOR_ENGINE_ROUTING=1` enforce /
`MK_SUPERVISOR_ROUTING_ADVISORY=1` record; default off; decision log
`logs/browser/supervisor_routing.jsonl`, deduplicated) documented in
`docs/SUPERVISOR-ROUTER-INTEGRATION.md`, with 8 tests in `tests/test_supervisor_engine_routing.py`.

2026-12-28 parallel upgrade waves (multi-agent):
- Rate limits: `wellfound_active_application_cap` classified as `account_cap` (underscore reason form).
- Answer rules: "affiliated with" / "procurement or contract award" → No; "cities are you available to
  work" → city; start/end month selects → January/December; `_option_matches` matches long-form "No, …".
- ATS: dead-domain navigation errors (`ERR_NAME_NOT_RESOLVED` etc.) → `skipped: expired_posting:
  domain_unreachable` in overflow apply; Greenhouse readiness selectors + bounded second wait; Ashby
  validation banner names the first invalid field; Ashby post-submit confirmation detection hardened
  (full-body read, differential phrasing, URL path confirmation, bounded polling).
- Platforms: ZipRecruiter modal repair pass + field-named skip reasons; generic direct handler checks
  `expired_posting`/already-applied before `no_submit_button`; Indeed `unavailable_posting_reason`;
  Wellfound answers custom questions before skipping; NaukriGulf login-wall skip
  (`naukrigulf_login_required`) + one transient nav retry; SimplyHired offsite overflow recording;
  MyGreenhouse 24 h email-verification skip memory.
- Multi-candidate: `candidate_data_roots()` (canonical + `~/.mk-autoapply-data` + `~/mk-autoapply-data`).
- Ops tooling: `scripts/ops/platform_health.py`, `platform_verify.py`, `candidates_report.py`,
  `schedule_tick.py` (+ tests).
- Handler (mk-handler-pilot): send-mode allowlist, résumé attachment, hourly/day caps + inter-send
  delay, policy flag wiring, durable send intent, failure retry backoff, Gmail thread-id capture,
  companies/recruiters population + `backfill_contacts.py`, mode-override draft cap, `handler_report.py`.
- Wave 4: form_filler label cleanup (`*`/`(required)`/`Required`), consent acknowledgements, OFAC
  sanctioned-country rule, expanded salary/compensation questions, contractor-basis via bank,
  most-recent-employer, GitHub build question, availability/address exact labels; Wellfound
  `answer_questions` falls back to `resolve_field_answer`; ZipRecruiter card activation re-locates
  the card by title once when the result list re-renders; `schedule_tick.py` / `handler_report.py`.

## [1.0.44] — 2026-12-24

Browser follow-ups on top of v1.0.43: real governor resource history + dashboard sparkline, per-domain
engine preferences and measured performance-history ordering, screenshot capability verification
(moli capability flags corrected), offline Stagehand policy validation, semantic-forms Phase A/B
observation run, synthetic form-preparation qualification (webkit + playwright_chromium promoted to
`form_preparation`), and a browser-retirement roadmap.

Form-preparation qualification: `scripts/ops/bench_form_preparation.py` on the synthetic
`apply_form.html` fixture — webkit and playwright_chromium pass 10/10 (inspect_form, validate
before/after, fill_field, select_option, upload_file, screenshot, no-submission guard, clean
teardown) → promoted to `form_preparation` scope (no authenticated/submission authority);
Chrome-required operations drop from 7 to 3 (authenticated, submission, confirmation).

## [1.0.43] — 2026-12-24

Multi-engine browser architecture: operating modes + engine enable/disable with rollback, operation-scoped engine qualification, lightweight discovery actually wired into the production discovery routine, driver tab registration + submission protection + fail-safe tab admission, Playwright Firefox/WebKit/Chromium engines, Chrome-independence reporting and dashboard engine management.

### Operating modes, qualification and routing

- `core/automation/browser_config.py` (new): 8 operating modes (auto, chrome_only, lightweight_first, no_google_chrome, chromium_free, eco, experimental, manual), family restrictions (Google Chrome, Chromium, lightweight, Firefox, WebKit, browserless, external, human), per-engine `enabled` + `scope`, manual `preferences[workflow]`, validated config with rollback snapshots (`logs/browser/engine_config.json`, env overrides `MK_BROWSER_MODE`/`MK_ALLOW_GOOGLE_CHROME`/`MK_ALLOW_CHROMIUM_FAMILY`), `engine_permitted()` precedence (safety > candidate > family > capability > mode > preference > qualification > resources > history).
- `core/automation/registry.py`: qualification states (`NOT_INSTALLED … APPLICATION_QUALIFIED`, `DISABLED`, `DEGRADED`, `QUARANTINED`), `qualification_state()`, config `disabled_by_config` gate, firefox/webkit/playwright_chromium probes; benchmark-required set extended.
- `core/automation/router.py`: mode/family/scope-aware `_allowed`, manual preference ordering, `NO_COMPATIBLE_ENGINE` reason + `missing_capability`/`recommended_action` on decisions, firefox/webkit in priorities.
- `core/automation/{engine_inventory,engine_metrics}.py` (new): composed engine rows + measured append-only execution metrics (tasks/success/failure/fallbacks/p50/p95).
- `core/automation/engines/playwright_browsers.py` (new): Playwright-managed Firefox, WebKit and bundled Chromium engines (isolated profiles under `~/.mk-autoapply-eval`, never Chrome cookies), factory + probes.
- `core/diagnostics/chrome_independence.py` (new): per-operation Chrome/Chromium independence report + measured workload percentages → `docs/CHROME-INDEPENDENCE.md`, `docs/bench/chrome_independence.json`.
- `scripts/ops/browser_modes.py` (new): show/mode/enable/disable/allow-chrome/allow-chromium/prefer/restore/validate/engines/independence/routes. `engine_admin.py` list now reports qualification states; `promote --scope`.

### Lightweight discovery activation (P0)

- `core/discovery/browser_fallback.py` (new): public board/career-page fallback — static fetch → Scrapling → qualified lightweight browser; mode-gated; bounded; jobs merged.
- `core/discovery/routine_step.py`: `run_browserless_discovery` runs the fallback after the ATS-API pass (empty boards + `ats_boards.career_pages`), merges jobs, reports `browser_fallback`; `MK_DISCOVERY_BROWSER_FALLBACK=0` disables.
- `core/discovery/providers/official_ats.py`: per-board job counts + `empty_boards`.
- `core/discovery/providers/lightweight_browser.py`: generic anchor extraction when fixture cards are absent, metrics recording.
- Verified read-only on real public data: 2 Greenhouse boards → 925 jobs via official API; `boards.greenhouse.io/anthropic` static miss → Lightpanda → 49 job links (~2.0 s) (`docs/bench/discovery_routing.json`).

### Tab lifecycle hardening (P0)

- `core/common/tab_registration.py` (new): `managed_new_page`, `new_driver_tab`, `adopt_page`/`adopt_new_pages`, `driver_tab`, `tab_is_protected`, `tab_id_for_page`; wired into ZipRecruiter replacement tabs, Indeed apply/offsite tabs + popups, NaukriGulf pass tabs, Wellfound direct tabs, builtin/portal-handoff popups.
- `core/common/lifecycle.py`: submission protection — `capture_submission_baseline` marks the tab `SUBMISSION_PENDING` (+ protects child popups); `verify_post_submit_outcome` resolves to COMPLETED/PROTECTED/FAILED. Driver wrappers (`mygreenhouse`, `ashby`, `indeed`, `direct.generic`) resolve protection on their own confirmation paths.
- `core/browser/tab_manager.py`: fail-safe admission (no more `fail_open`), corrupt-registry preservation + `repair` (verified `mk-tab:` markers only), atomic cross-process `reserve_tab`/`release_reservation`, parent-child popups, dead-owner lease fencing, protected tabs can never be closed by watchdog/cleanup/release (`force=True` required), `resolve_submission`.
- `scripts/ops/browser_manager.py repair`.

### Chrome optionality and dashboard

- `core/common/browser.py`: refuses to launch Google Chrome when the operating mode forbids it (blocking mode families: `no_google_chrome`, `chromium_free`, family toggles).
- `scripts/web/browser_intel_data.py`: `engineManagement` (mode, per-engine controls, operations, tasks/latency, alerts), `independence`, `resourceHistory`; reason paths sanitized.
- `scripts/web/web_server.py`: private `POST /api/browser/{mode,engine,family,prefer,restore,cleanup}` + `GET /api/browser/routes`.
- `web/src/components/EngineManagementSection.jsx` (new) mounted in Browser Intel; `App` passes refresh.

### Benchmarks, tests, docs

- Artifacts: `docs/bench/{engine_comparison,chrome_independence,browser_resource_report,discovery_routing,engine_verification}.json` plus per-engine bench files; `scripts/ops/bench_compare.py`, `bench_discovery_routing.py`, `sync_plan.py`.
- Qualification: obscura/moli/webkit/playwright_chromium promoted discovery-only with evidence; firefox blocked (headless launch failure on this host).
- Tests: `test_browser_operating_modes` (21), `test_tab_lifecycle_p0` (18), `test_lightweight_discovery_activation` (9), `test_chrome_disabled_acceptance` (10).
- Docs: `BROWSER-ENGINE-ARCHITECTURE`, `BROWSER-OPERATING-MODES`, `ENGINE-COMPATIBILITY-MATRIX`, `ENGINE-QUALIFICATION`, `LIGHTWEIGHT-DISCOVERY`, `TAB-LIFECYCLE`, `BROWSER-ROLLBACK`, `CHROME-INDEPENDENCE`, `SYNC-PLAN`.
- No campaign resumed, no cron resumed, no live submission, no commit/tag/push.

## [1.0.42] — 2026-12-24

Browser tab lifecycle management for V1: centralized cross-process TabManager with registry, leases, per-candidate/global limits, single warm idle reusable tab + marker-based reuse, watchdog classification/cleanup, `get_context` integration and `browser_manager.py` CLI. 32 new tests (680 total OK).

### Browser tab management (V1)

- `core/browser/tab_manager.py` (new): `TabManager`/`TabLimits`/`TabRecord`/`TabState`; cross-process registry `logs/browser/tabs.json` (file lock + atomic write), `window.name` identity markers + CDP target ids, ownership leases with heartbeat/expiry, admission limits (application 2, discovery 1, regular 3, popup 1, global 6/8; env `MK_TAB_*` or `logs/browser/limits.json` overrides), reuse pool (max 1 warm idle tab per candidate), watchdog classification (ACTIVE/COMPLETED/FAILED/IDLE/ABANDONED/BLANK/POPUP/MANUAL_REVIEW/SUBMISSION_PENDING/PROTECTED/CLOSED) and safe cleanup (Playwright page close or CDP `/json/close/<targetId>`), statistics, fail-open behaviour.
- `core/common/browser.py`: `get_context` acquires tabs via the manager (reuse → admission → create → register → refresh redacted URL → `finally` keep-warm-or-close); exceptions close the tab and propagate; `tab_domain` tabs no longer persist forever.
- `core/orchestration/supervisor.py`: `_tab_hygiene()` runs the watchdog sweep every `MK_TAB_MONITOR_INTERVAL_SEC` (15 s default).
- `scripts/ops/browser_manager.py` (new): `status | tabs | inspect | cleanup --dry-run|--apply | close-idle | stats | doctor` with `--candidate`, `--root`, `--port`, `--profile`, `--all-managed`, `--json`; cleanup reports tabs/memory before→after, preserved and needs-review.
- Tests: `tests/test_tab_manager.py` (25), `tests/test_browser_manager_cli.py` (6), `tests/test_tab_manager_chrome.py` (real temp-Chrome integration, opt-in `MK_BROWSER_TESTS=1`, passed). Full suite 680 OK (26 skipped) — was 648.
- Docs: `docs/BROWSER-TAB-MANAGEMENT.md`.

## [1.0.41] — 2026-12-24

Release roll-up for the headless-engine architecture pass (P1–P6): lightweight browser engines (Lightpanda/Obscura/Moli) installed and benchmarked behind capability-gated adapters and a `benchmark_required` qualification gate (Lightpanda promoted, discovery only); adaptive JS discovery fallback and governor-driven engine capacity; classification-assisted label filling (`MK_SEMANTIC_FILL=1`) and verification-ledger wiring (`MK_VERIFICATION_LEDGER=1`); engine lifecycle hygiene and supervisor startup recovery; Browser Intelligence dashboard tab; P6 final validation harness and completion report. All new runtime paths are default-off or discovery-only; live campaign stays STOPPED; nothing committed or deployed.

### P6 — final validation

- `scripts/ops/final_validation.py` (new): one-command harness recording unit suite, targeted
  integration modules, isolation suites, 4-worker load test, bounded soak test (repeated
  navigate + page create/destroy cycles per engine), SIGKILL failure-recovery test, version
  parity, deliverable docs and privacy audit into `docs/bench/final_validation.json`.
- Version bumped `1.0.40 → 1.0.41` via `scripts/ops/version_sync.py --bump` (VERSION, README
  badge, web/package.json, web/index.html synced; snapshot and web bundle rebuilt).
- Docs: `docs/COMPLETION-REPORT-2026-12-24.md` (status-labelled completion report).
- Tests: `tests/test_final_validation_helpers.py` (record parser + PII sweep helper).

### P5 — dashboard: Browser Intelligence tab

- `scripts/web/browser_intel_data.py` (new): `build_browser_intelligence(root)` composing engine
  catalog rows (installed/routable/reason/discovery/application/pinned version), resource-governor
  state + snapshot + computed limits (apply/discovery/engine), managed engine process + orphan
  summary, benchmark summary from `docs/bench/engine_bench.json`, verification-ledger review queue
  (sanitized URLs, pending count, per-state counts), latest maintenance tick summary. Every section
  degrades gracefully when its data source is absent.
- `scripts/web/build_web_data.py`: overview payload now includes `browserIntelligence`; public
  snapshot (`public_snapshot`) still excludes it (aggregate-only public build unchanged).
- Front-end: new `web/src/components/BrowserIntelSection.jsx` (governor panel, engine catalogue
  table, running-engine table, benchmark table, review-queue table, maintenance line) + "Browser
  Intel" tab in `web/src/App.jsx`, hidden on the public static snapshot (shown only when the
  private `/api/overview` payload contains the section). `npm run lint` clean; rebuilt
  `web/dist` with `VITE_BASE=/mk-autoapply/`.
- Tests: `tests/test_browser_intel_data.py` (11). Full suite: 645 tests OK (25 skipped) — was 634.
- Docs: `docs/DASHBOARD-BROWSER-INTEL.md`.

### P4 — parallelism & resilience: engine capacity, lifecycle hygiene, recovery

- `core/orchestration/resources.py`: `ResourceGovernor.engine_limit(base)` — lightweight engine
  capacity per state (green=base, yellow=base−1, orange=min(2, base//2), red=0, recovery=max(1,
  base//2)).
- `core/discovery/routine_step.py`: `governor_capacity(governor)` helper (returns None for
  legacy governors) passed into `ProviderRegistry(capacity=...)`;
  `providers/registry.py` + `providers/lightweight_browser.py`: `capacity` callback,
  `effective_cap()`, zero-capacity refusal `discovery_throttled:engine_capacity`; deadline-free
  static cap preserved when capacity unavailable/erroring.
- `core/orchestration/engine_hygiene.py` (new): `inspect_engines()` (managed engine age/RSS/CDP
  health/idle eligibility + orphan binaries) and `cleanup_engines(apply=False, idle_timeout_min=10,
  kill_orphans=False)` — dry-run default, verified graceful shutdown of idle-eligible managed
  engines, optional verified orphan termination.
- `scripts/ops/maintenance_tick.py`: `--engine-hygiene`, `--engine-idle-min` flags, `report["engines"]`
  and summary line.
- `core/orchestration/supervisor.py`: read-only `_engine_startup_hygiene()` at supervisor start
  (prunes dead engine registry entries, logs orphans/idle engines; never terminates).
- Tests: `tests/test_parallel_hygiene.py` (12, incl. real Lightpanda shutdown by hygiene).
  Full suite: 634 tests OK (25 skipped) — was 622.
- Docs: `docs/RESOURCE-GOVERNOR.md`.

### P3 — application intelligence: classification-assisted filling + verification-ledger wiring

- `core/forms/assist.py`: deterministic classification-assisted label resolution — maps a
  label-less / technical-identifier control to its snapshot element (DOM index + tag re-check)
  and substitutes the canonical question phrase for a confident canonical key (≥ 0.75, never
  `custom_question`/`needs_review`); resolution still goes through `resolve_field_answer`
  (profile → verified bank → policy). Never produces an answer value; never overrides readable
  labels; unresolved synthetic labels are skipped silently (not recorded as unknown questions).
- `core/common/form_filler.py`: new independent flag `MK_SEMANTIC_FILL=1` (default off). Wrapper
  captures a pre-fill snapshot when either flag is on, passes it to `_fill_form_fields_impl`
  via new optional `semantic_snapshot` parameter, runs the audit only when `MK_SEMANTIC_FORMS=1`.
  Applied to text/select/combobox loops. With both flags off the code path is unchanged.
- `core/forms/snapshot.py`: `SNAPSHOT_JS` container-label fallback now ignores `<label for=…>`
  bound to a *different* control (sibling label bleed misclassified label-less fields).
- `core/common/lifecycle.py`: verification-ledger wiring at the shared pre/post-submit funnel,
  behind `MK_VERIFICATION_LEDGER=1` (default off): `capture_submission_baseline` records a
  `SubmissionIntent` before the click (`SubmissionBaseline.attempt_id`);
  `verify_post_submit_outcome` keeps its signature and appends the outcome (`submitted` →
  CONFIRMED with fresh `confirmation_page` evidence; `failed` → VALIDATION_FAILED; unknown /
  blocked / email-verification → SUBMISSION_UNKNOWN). Ledger dir `MK_VERIFICATION_DIR` or
  `logs/verification`; ledger errors are swallowed.
- Tests: `tests/test_semantic_fill_assist.py` (9 incl. real-DOM Chrome test on new fixture
  `tests/fixtures/forms/labelless_form.html`), `tests/test_verification_ledger_wiring.py` (6).
  Full suite: 622 tests OK (25 skipped) — was 607.
- Docs: `docs/SEMANTIC-FORMS.md`, `docs/APPLICATION-VERIFICATION.md`.

### P2 — discovery optimization: adaptive JS fallback + governor admission

- `core/discovery/manager.py`: `html_listing` preference adds `lightweight_browser`;
  new `browser_listing` kind; **adaptive JS fallback** — when the browserless provider returns
  0 jobs or raises, the manager makes one attempt through the qualified lightweight engine
  (`lightweight_browser`), records `selected_provider` / `fallback_from` / `fallback_reason` /
  `fallback_provider` / `fallback_jobs` (or `fallback_skipped`) in the decision log, and never
  falls back for explicit `provider=` or `extra={"js_fallback": False}`. Provider exceptions are
  captured into `errors` instead of crashing the manager.
- `core/discovery/providers/lightweight_browser.py`: shared resource-governor `admission`
  predicate checked before an engine launch (`discovery_throttled:governor`), bounded
  concurrency (`max_concurrent`, env `MK_LIGHTWEIGHT_MAX_CONCURRENT`, default 2;
  `discovery_throttled:max_concurrent_reached`), slot always released in `finally`.
  `ProviderRegistry(admission=...)` wires the predicate into the provider.
- `scripts/ops/bench_discovery.py`: new `adaptive_routing` benchmark — static fixture 6 jobs via
  scrapling in 4 ms with 0 engine launches; JS fixture falls back to Lightpanda, 4 jobs,
  1.215 s, 1 launch (`docs/bench/discovery_bench_p2.json`).
- Tests: `tests/test_discovery_routing.py` (11: adaptive fallback paths, disabled/skip reasons,
  explicit-provider no-fallback, admission denial, concurrency cap, slot release on crash,
  live Scrapling-miss → Lightpanda fallback on a local JS fixture).
- Docs: `docs/DISCOVERY-PROVIDERS.md` (provider row, selection, adaptive fallback, admission),
  `docs/INTEGRATION-BENCHMARKS.md` (P2 measurements).

### Lightweight headless engines — install, benchmark, discovery provider, qualification gate

- Installed three lightweight engines in an isolated eval tree (`~/.mk-autoapply-eval/engines`,
  outside both repos): **Lightpanda v1.0.10** (AGPL-3.0), **Obscura v0.2.9** (Apache-2.0, default
  render build — no stealth), **Moli v1.1.35** (MIT/Apache-2.0); sha256 recorded for each artifact.
- Add `core/automation/engines/`: `BrowserEngine` contract + `EngineCapability` flags +
  `CapabilityError`, `BrowserProcessManager` (atomic port reservation, blocked candidate ports
  9222/9223/9224, PID+start-time registry, graceful→forced shutdown, orphan detection, process-tree
  RSS/CPU), shared `CdpBrowserEngine` (Playwright `connect_over_cdp`), adapters for
  Lightpanda/Obscura/Moli + a headless Chrome baseline. Application ops (`fill_field`,
  `upload_file`, `inspect_form`, `capture_evidence`) raise `CapabilityError` on lightweight engines.
- Add `core/discovery/providers/lightweight_browser.py` (discovery provider driven by a qualified
  engine; public-URL guard, `JOB_CARDS_JS` extraction, `NormalizedJob` normalization, verified
  shutdown). Registered disabled-by-default in `default_providers`.
- Registry/router: `lightpanda`/`obscura`/`moli` in `ENGINE_CATALOG` (discovery-only, requires
  browser), binary probes, and a **`benchmark_required` gate** (`engine_qualification`: env
  `MK_ENABLE_<ENGINE>=1` or qualification file `promoted`). Discovery priority adds them between
  `crawl4ai` and `playwright_native`; application priority unchanged. `mk doctor` lists installed
  but not-routed engines.
- Add `core/automation/stagehand_assistant.py`: optional Stagehand policy wrapper — redacted
  form outlines only (no values), strict classification validation, disabled by default; Stagehand
  4.5.0 installed only in an isolated venv (`~/.mk-autoapply-eval/venvs/stagehand`).
- Add `scripts/ops/bench_engines.py` (7 local fixture workloads, repeats, p50/p95, RSS/CPU,
  multi-tab, worker scaling, shutdown/orphan check), `scripts/ops/probe_engine_live.py` (bounded
  read-only public page probe), `scripts/ops/engine_admin.py`
  (list/health/orphans/shutdown/cleanup/promote/demote/route/benchmark), fixture set
  `tests/fixtures/engines/`.
- Benchmark results (`docs/bench/engine_bench.json`, `docs/HEADLESS-ENGINE-BENCHMARKS.md`):
  all four browser engines pass 7/7 fixture workloads; HTTPX 2/7. Idle RSS: Chrome headless
  813 MB, Lightpanda 30 MB, Obscura 24 MB, Moli 42 MB; 4 workers aggregate 162/134/230 MB vs
  Chrome 3 workers 2.8 GB; 0 orphans after shutdown.
- **Lightpanda promoted (discovery only)** in the qualification file with benchmark evidence;
  Obscura/Moli stay `benchmark_required`. Reversible via `engine_admin.py demote lightpanda`.
- Tests: `tests/test_browser_engines.py` (18: capability policy, registry gate, qualification
  file, process manager safety, discovery-provider unit + live lightpanda fixture, live engine
  static/dynamic tests), `tests/test_stagehand_assistant.py` (7). Nothing wired into live
  campaign drivers; STOP file and cron state unchanged; no candidate data touched.
- Docs: `docs/BROWSER-ENGINES.md` (install record, engine layer, admin commands, rollback),
  `docs/HEADLESS-ENGINE-BENCHMARKS.md`.

### Open-source automation intelligence — browserless discovery, routing, verification, diagnostics

- Add `core/discovery/` multi-provider browserless discovery: canonical `NormalizedJob` schema,
  shared-catalog writer with content hashes/provenance, adaptive dispatcher (bounded
  concurrency, per-origin gates, retry budget, rate-limit cooldown, cancellation, governor
  admission hook), and providers `official_ats` (public Greenhouse/Lever/Ashby JSON), `httpx`
  (public JSON feeds, SSRF guard), `scrapling` (versioned selector profiles + JSON-LD +
  validated adaptive recovery flagged `needs_review`; application/login profiles rejected),
  optional `crawl4ai` (disabled default, reuses local dispatcher) and optional `firecrawl`
  (disabled default, hosted map client, public-URL/candidate-field guards, credit tracking).
- Add `core/automation/`: engine capability catalog, read-only engine probes, and
  `AutomationRouter` with persisted decisions and safe-fallback policy (never falls back on
  restriction categories or after submit intent; unauthorized submit routes to human review).
- Add `core/forms/`: privacy-aware semantic form snapshots (`@eN` refs, has_value only, six
  invalidation events) and deterministic canonical field classifier with sensitive/unknown
  flags.
- Add `core/verification/ledger.py`: append-only submission intent/outcome ledger with six
  states, fresh/identity-matched evidence validation and retry rules (post-intent never
  retried).
- Add `core/diagnostics/` + `scripts/ops/mk_doctor.py`: read-only, timeout-bounded, redacting
  JSON diagnostics (`--json`, `--check`, `--connectors`) and connector registry.
- Add `scripts/ops/upstream_research.py` (+ `docs/upstream_repos.json`) and
  `scripts/ops/bench_discovery.py`; local fixture benchmarks (0.55 ms/page, ~53 MB RSS,
  0 browser launches) and docs under `docs/OPEN-SOURCE-RESEARCH.md`, `DEPENDENCY-DECISIONS.md`,
  `DISCOVERY-PROVIDERS.md`, `AUTOMATION-ROUTER.md`, `BROWSER-ENGINES.md`, `SEMANTIC-FORMS.md`,
  `APPLICATION-VERIFICATION.md`, `RESOURCE-GOVERNOR.md`, `PLATFORM-DIAGNOSTICS.md`,
  `INTEGRATION-BENCHMARKS.md`, `SCALING.md`.
- Dependencies added (dev/live shared venv): `httpx==0.28.1`, `psutil==7.1.3`,
  `scrapling==0.5.4` (parser only — upstream `scrapling.fetchers` is broken in 0.5.4:
  missing `playwright_blocker`). Playwright stays 1.65.3 (upgrade deferred).
- Tests: 46 new tests in `test_discovery_providers.py`, `test_automation_router.py`,
  `test_semantic_forms.py`, `test_verification_ledger.py`, `test_doctor.py`. Full suite:
  552 tests OK (24 skipped).
- Nothing activated: no live submissions, no candidate activation, STOP/paused states and
  cron jobs unchanged.

### Browserless discovery wired into the daily routine (dry-run first)

- Add `core/discovery/routine_step.py` + `scripts/ops/browserless_discovery.py`: reads
  `ats_boards.{greenhouse,lever,ashby}`, runs `DiscoveryManager` with providers built from
  `ProviderRegistry(admission=governor_admission(ResourceGovernor()))`, fetches all titles for
  the shared catalog (`--titles all`, legacy `ai` filter kept), dry-run unless `--apply`,
  `--distribute` for un-stopped candidates, STOP/PAUSE skip, JSON report in `logs/discovery/`
  and decision log. `OfficialAtsProvider`/`HttpxProvider`/`Crawl4AIProvider` accept the
  admission callback and pass it to their dispatchers; `official_ats` can fetch unfiltered
  board postings for shared discovery.
- Wire into `scripts/ops/routine.py` (`--browserless-discovery`, `--discovery-apply`,
  `--discovery-distribute`, `--discovery-max-boards`, `--discovery-titles`) and
  `scripts/ops/maintenance_tick.py` (`--browserless-discovery`, `--browserless-apply`,
  `--browserless-distribute`, `--browserless-max-boards`); Hermes daily maintenance wrapper now
  passes `--browserless-discovery` (dry-run, no apply) at 03:30 IST.
- Live dry-run smoke (public boards, no browser): 6 Greenhouse boards → 3,084 jobs / 0 errors /
  3.27 s; 4 Lever+Ashby boards → 601 + 1,214 jobs / 0 errors / 3.04 s; governor green. In the
  live runtime with `STOP` present the CLI reports `skipped: stop_file_present`.
- Tests: `tests/test_discovery_routine_step.py` (13 tests). Full suite: 565 tests OK (24 skipped).

### Semantic form snapshots wired into the form filler behind `MK_SEMANTIC_FORMS=1`

- Add `core/forms/integration.py` (capture/audit bridge) and refactor
  `core.common.form_filler.fill_form_fields` into a thin wrapper over
  `_fill_form_fields_impl` with the identical signature: flag off → unchanged behaviour; flag
  on → pre/post snapshots + one JSON audit line in `logs/forms/snapshot_audit.jsonl`
  (classified controls, unfilled required, unknown/sensitive for review, added/removed fields).
  The audit never fills, answers, clicks or alters the returned tuple; audit errors are swallowed.
- `SNAPSHOT_JS` label resolution now falls back to the nearest label/legend in a small field
  container (≤ 4 controls), fixing label-less Greenhouse/react-select comboboxes without
  grabbing unrelated form labels.
- Validation: real Chromium DOM against `tests/fixtures/forms/apply_form.html` (snapshot →
  classification → fill with flag on → audit + no submit) and a read-only live snapshot of a
  public Greenhouse application form (`job-boards.greenhouse.io/anthropic/jobs/5437172008`):
  55 controls, 35 classified, 0 unlabeled, 22 required, 25 sensitive, 21 needs_review; nothing
  filled or submitted.
- Tests: `tests/test_semantic_forms_wiring.py` (6 tests, incl. the local-Chromium DOM test).
  Full suite: 571 tests OK (24 skipped).

## [1.0.40] — 2026-12-24

### Multi-candidate safety, adaptive resource governor, browser hygiene, cleanup & root migration

- Add `core/orchestration/resources.py`: dependency-free adaptive resource governor
  (macOS `vm_stat`/`sysctl` + Linux `/proc/meminfo` + `ps`) with GREEN/YELLOW/ORANGE/RED/RECOVERY
  hysteresis; supervisor gates new apply/discovery workers based on memory, load and automation RSS.
- Extend `scripts/ops/cleanup.py`: multi-root `--data-root`, old `*.bak-*` retention, and safe
  Chrome cache pruning for closed managed profiles only (`--browser-cache`), never cookies/logins,
  with symlink-escape protection and active-profile skipping (dry-run default).
- Add `core/orchestration/browser_hygiene.py` + CLI: discover managed Chrome instances, report
  tab/runner/RSS state, close only verified idle managed browsers (0 tabs, no active runner);
  personal Chrome is never touched.
- Add `scripts/ops/maintenance_tick.py` + hourly/daily Hermes cron wrappers (local delivery).
- Add `scripts/ops/migrate_roots.py`: dry-run/apply/verify/rollback candidate data-root
  consolidation with SQLite online backups, path rewriting, registry merge, idempotency and
  running-Chrome refusal; preserved STOP/paused state.
- Fix `core/candidates/resume_parser.py`: decimal years (`3.6+ years`), scheme-less LinkedIn/GitHub
  links, cloud-support skills. Refresh MK-0003 resume parse + answers; fix MK-0002 salary 10× error.
- Consolidate MK-0002 workspace/registry into canonical `~/mk-autoapply-data` (source preserved;
  backup manifest under `system/migrations/`); reclaim ~653 MB of disposable Chrome caches/logs.
- Tests: new `test_resources.py`, `test_browser_hygiene.py`, `test_migrate_roots.py`, extended
  `test_cleanup.py`; fixed date-fragile orchestration test and scrape mock. Full suite green.


- Normalize remote Wellfound role URLs. Require explicit NaukriGulf API receipts and report ambiguous submissions separately.
- Compare remote sources and flag disputed claims and stale listing restrictions.

- Browse Global Remote platform research, geographic evidence and dated candidate pricing offline.

- Compare isolated candidate histories with V4 recovery states and flag conflicting listings.
- Stage reviewed AUTOJOB snapshots in isolated private batches with source coverage and optional local summaries.
- Prepare candidate scopes and reconcile Handler evidence against private ledger projections.
- Add offline company details, portable tasks, document previews and discovery reporting.
- Add an optional offline ATS discovery preview with UTC posting dates and duplicate explanations.

- Add `core/orchestration/task_queue.py` + `scripts/ops/tasks.py`: SQLite WAL durable task queue
  with atomic claims, lease expiry, worker fencing, idempotency keys and submission-intent safety
  (expired submission intent → SUBMISSION_UNKNOWN, never retried). Tests: `test_task_queue.py`.
- Add `scripts/ops/shared_discovery_sync.py`: normalise owner+candidate ATS overflow queues into
  the canonical shared catalog (dry-run default; optional distribute; respects STOP/paused).
  Applied live: 1,224 jobs ingested → active catalog 1,000. Tests: `test_shared_discovery_sync.py`.
- Add `scripts/ops/privacy_audit.py`: read-only Git tree + history PII exposure audit; live audit
  confirmed mk-handler-pilot history still contains knowledge/answers.json, knowledge/profile.json
  and 6 resume PDFs (rewrite deferred pending explicit owner authorization). Tests: `test_privacy_audit.py`.

- Candidate ops: MK-0002 `preferences.json` aligned (canonical keys); disabled candidate_schedules created
  for MK-0002 (dry_run, 25/day) and MK-0003 (live, 30/day, still STOPped) with IST 09–18 window.
- `portal_batch.py`: rate-limit blocks now persist the 10-minute Indeed/SmartApply cooldown file
  (stops subsequent live batches from hammering the account); maintenance tick daily also syncs
  public queues into the shared catalog (`--shared-sync`).
- Indeed SmartApply: broader confirmation phrases + bounded 8 s confirmation poll after submit
  (reduces false `modal_incomplete_after_submit`); tests added.

## [1.0.39] — 2026-12-21

### NaukriGulf deep research → API-first applier + docs

- Reverse-engineered the apply pipeline: clicking Apply calls
  `POST /spapply/jobapplier/apply/v2?locationId=80&nationality=` with headers
  `appid: 205`, `systemid: 2323` and JSON `{xz,isFormBasedApply,jobId,jobType:"WEB",
  source:"self",QUPChecked,applyReadyStatus:"Y"}`; success = `{"status":200,
  "layerCode":200,"message":"You have Applied on the Job"}`. The simJobs redirect page
  never says success — that was the false-negative in the old classifier.
- Driver now API-first: eligibility/expired pre-check → claim → in-page fetch apply →
  classify API json (`naukrigulf_api_success` / `already_applied` / `form_required` with
  DOM+g+gate fallback). Verified: 4 fresh UAE submissions via API; applied-count on
  NaukriGulf jumped 14 → 21 during testing; logged 3 additional API-tested submissions
  (Murphy AI, Stellar Technologies, Crucifer AI).
- Fast per-pass ledger snapshot prefilter (blocked companies skipped in µs — queue sweeps
  ~10× faster) + closed-tab resilience: worker retries up to 6 passes with a fresh tab;
  page-closed errors no longer trigger cooldown (only network errors do).
- Profile 78% → **79%** (set Notice Period = Immediately); research documented in
  `docs/NAUKRIGULF_AUTOMATION.md` (site map, selectors, apply API, gate fields, external
  apply routing, limits, remaining profile items).
- Tests: `tests/test_naukrigulf.py` 10 tests (API classification, pagination, eligibility).

## [1.0.38] — 2026-12-21

### Indeed India (`in.indeed.com`) SmartApply, Direct ATS & Rate-Limit Reliability

- **Regional Apply Hydration (`core/platforms/indeed/driver.py`)**: Fixed false
  `unavailable_offsite_ats` skips on `in.indeed.com` where `[data-testid="viewjob-indeed-apply-loading"]`
  remained disabled indefinitely while `www.indeed.com/viewjob?jk=<jk>` immediately resolves the
  live `smartapply.indeed.com` link; search cards now preserve `listing_url` (`in.indeed.com`)
  for accurate market authorization while resolving the SmartApply URL cleanly.
- **India Work Authorization & Verbose Option Matching**: Fixed `_job_country` / `_authorization_policy`
  so `SmartApply` `/form/ooc-question` prompts (`"Are you authorized to work in India without visa sponsorship?"`)
  and `Right to work` option cards (`_pick_auth_option`) resolve truthfully to `"Yes"` from
  `profile.country == "India"` + `listing_url`, instead of failing on `"sponsor"` substring matches
  or inheriting international `"No"` defaults; added checkbox `<fieldset>` (`multi-select-question`)
  and `location-locality` support, local-phone digit stripping when the dial-code dropdown matches,
  nested preload+inner iframe piercing in `_resolve_apply_root`, and early `indeed_configuration_error`
  / `indeed_step_validation` detection.
- **Overlay Clicks, `/applystart` Redirects, Status & Cooldown**: Cleared inert `<ifl-portal>`
  pointer-intercepting backdrops before card clicks; followed `indeed.com/applystart` / `rc/clk`
  redirects before Direct Career Apply ATS detection; normalized `awaiting_submit` / `blocked` ledger
  statuses in `scripts/run.py`; added multi-location `indeed_regions` (`locations`) and `--region`
  forwarding in `scripts/ops/supervise.py`; halted immediately on `rate_limited` with a 10-minute
  cooldown (`logs/indeed_cooldown.txt`) so supervisors back off cleanly.
- **Regression Tests**: Added `tests/test_indeed_india.py` covering unit + real Chromium fixtures
  (8 tests passing under `MK_BROWSER_TESTS=1`).

## [1.0.37] — 2026-12-21

### NaukriGulf apply-flow research findings applied

- Researched the live site: Applied Jobs page (`/mnj/userProfile/whtma`) shows 14 applied
  (8 Easy / 6 External) all "Application Submitted" — our submissions are genuine.
  `myHome` "Applies (50)" recommendations are mostly 5–10 yr roles vs profile 3 yrs.
- `_find_apply_button` now polls up to 8 s for the hydrated `Apply` / `Easy Apply` button
  — fixes the false `no_apply_button` skips (Murphy AI, Crucifer) caused by checking
  before React renders the button.
- Fast pre-claim ledger check: closed companies are skipped WITHOUT opening their job
  page (queue sweeps sped up ~5×; privacy/no extra load).
- NaukriGulf + Indeed supervisors relaunched (5 platforms live: naukrigulf, indeed,
  ziprecruiter, mygreenhouse, simplyhired).

## [1.0.36] — 2026-12-21

### NaukriGulf rate-limit resilience

- Discovery burst (100+ page loads) triggered a transient NaukriGulf throttle: 90 rows
  logged `naukrigulf_nav_error: net::ERR_ABORTED`. Fixes:
  - Network/browser infra failures (`net::err_*`, `err_aborted`, `err_connection`,
    `err_timed_out`, `err_name_not_resolved`) are now company_guard infra markers → they
    never burn a company (all 90 fresh jobs recovered as unblocked).
  - Driver: polite 2–4.5 s pacing per job, abort pass + write a 15-minute cooldown
    (`logs/naukrigulf_cooldown.txt`) after 3 consecutive network/browser errors; skips
    the pass while the cooldown is active.
  - Discovery now runs only when fewer than 20 fresh (unblocked) queued jobs exist, with
    lighter bounds (`--limit 100 --max-pages 2`), so routine passes stop hammering the
    site.
- Fresh queue: 121 NaukriGulf jobs queued, **90 unblocked** (Stellar, Crucifer AI,
  Fortinet, Talabat, Murphy AI …). Site reachable again in Chrome; session intact.

## [1.0.35] — 2026-12-21

### NaukriGulf auto-apply overhaul (why it stalled + fixes)

- **Diagnosis**: today 97 naukrigulf rows → 4 submitted; the 30-job queue was 100% closed
  companies (0 unblocked) so supervisors spun on skips; 11/16 real attempts failed as
  "not eligible" because postings required 5–13 yrs (profile = 3 yrs); discovery lacked
  pagination and only used 2 locations.
- **Discovery v2 (`scripts/tools/discover_naukrigulf.py`)**: 12 AI/ML keywords × UAE
  locations (dubai, abu-dhabi, uae) × paginated URLs (`<slug>-jobs-in-<loc>-N`), UAE-only
  filter, AI-title regex, dedupe, and company-guard pre-filter (never queues closed
  companies). First pass: 431 cards scanned → **60 new fresh UAE jobs queued** (queue
  30 → 90). Discovery now runs automatically before every NaukriGulf apply pass
  (`run_naukrigulf`).
- **Driver pre-checks before claim/click** (`core/platforms/naukrigulf/driver.py`):
  parse `Experience X - Y Years` and expired-posting text from the job page; skip
  `naukrigulf_experience_mismatch` (min yrs > profile yrs) or `job_expired` without
  burning the company (added to company_guard non-attempt skip reasons together with
  `no_apply_button` / `naukrigulf_expired`). Confirmation polling (6 × 1 s) for
  "successfully applied" toasts before classifying; abort cleanly when the browser page
  is closed mid-pass instead of logging dozens of nav failures.
- Verified on site: NaukriGulf's "Applied Jobs" page (14 applied — 8 Easy / 6 External)
  lists our submissions as "Application Submitted".
- Tests: `tests/test_naukrigulf.py` 8 tests (pagination URL, experience parse/eligibility,
  classification).

## [1.0.34] — 2026-12-21

### NaukriGulf (Dubai) applier + SimplyHired apply path fixed

- **NaukriGulf platform** (`core/platforms/naukrigulf/driver.py`, `run_naukrigulf` in
  `core/runner/workers.py`): consumes `queue/portal_naukrigulf.jsonl`, applies via the
  logged-in session — clicks `Easy Apply`/`Apply`, classifies the result page
  (`successfully applied` → submitted; `register/page1?applyNotReady` profile gate is
  filled and submitted; `simJobs` redirect → skipped with honest reason), mandatory
  company guard + claim, ledger row for every attempt. Wired as
  `scripts/run.py --platform naukrigulf` and into the daily routine (`PLATFORMS`).
  Manual test run: 3 submitted (Emirates Technology, Saeed Ahmad Lootah, Abay).
- **SimplyHired fixed & included in routine**: `run.py --platform simplyhired` used to be
  discovery-only; it now discovers into `portal_simplyhired_<cc>.jsonl` and then applies
  the queues through `portal_batch.py` (Indeed handoff) for every configured country.
  `simplyhired` added to routine `PLATFORMS`.
- **Company guard in `portal_batch.py`**: claim before apply, ledger skip on
  `company_already_applied`/`company_already_attempted`, release on non-submitted — the
  one-company/one-attempt rule now covers Glassdoor/SimplyHired batches too.
- Tests: `tests/test_naukrigulf.py` extended (classify succeeded/gate/unconfirmed); full
  suite 312 OK.

## [1.0.33] — 2026-12-21

### Migration integrity checksums & digest-verified resume extraction review

- **Owner Migration Integrity & Fail-Closed Rollback (`core/candidates/migration.py`)**:
  - Added full `workspace_checksums` and ledger SHA-256 verification on migration, rejected destructive `--force` overwrite on existing owner workspaces, and refused rollback if `migration_manifest.json` or workspace checksums were altered.
- **Explicit Resume Review Workflow (`core/candidates/storage.py`, `scripts/web/web_server.py`)**:
  - Added `_resume_review_digest()` SHA-256 binding, blocked direct `lastParsedResume` mutation via `PUT /api/candidates/<id>`, and added `POST /api/candidates/<id>/resume-review` plus dashboard review UI with async race guard.

## [1.0.32] — 2026-12-21

### Fail-closed isolation, public privacy hardening, timezone scheduler & PDF/DOCX safety

- **Fail-Closed Admin Auth & Public Showcase Privacy (`scripts/web/web_server.py`, `scripts/web/build_web_data.py`, `web/src/components/OverviewSection.jsx`)**:
  - Enforced server-side session revocation on `/api/auth/logout`, strict `target.is_relative_to(dist_root)` static containment against symlink/sibling escapes, and auth protection on `/api/overview` and `/api/applications`.
  - Scrubbed public build `snapshot.json` via `public_snapshot()` so only approved aggregate counts render in the public bundle (zero candidate PII), verified by `web/tests/public-overview.mjs` and `web/tests/public-assets.mjs`.
  - Reported unverified background process launch state (`outcome unverified`) and caught `OSError` on dashboard spawn actions.
- **Strict Non-Owner Guardrails & Fail-Closed CDP (`core/candidates/context.py`, `storage.py`, `core/common/browser.py`, `core/platforms/wellfound/driver.py`)**:
  - Blocked unverified non-owner live submissions (`non_owner_submission_not_verified`), reserved owner privileges strictly for `MK-0001`, failed closed when CDP `--user-data-dir` ownership cannot be inspected (`ps_unavailable` / `cdp_process_not_found`), and removed unverified Wellfound candidate answer heuristics.
- **Timezone-Aware Bounded Scheduler & Strict PDF/DOCX Parsing (`core/candidates/scheduler.py`, `resume_parser.py`, `logger.py`, `throttle.py`, `requirements.txt`)**:
  - Added advisory locking, runner timeout isolation, strict timezone-aware daily/weekly quota checks, `all`-alias live quota bypass rejection, and malformed candidate CSV isolation (`application_ledger_unreadable`).
  - Added `pypdf` strict encrypted/unreadable PDF rejection, bounded 10 MB DOCX `word/document.xml` reads, and explicit `manual_review_required` persistence.

## [1.0.31] — 2026-12-21

### SmartRecruiters OneClick UI CTA, multi-step wizard & public feed URL fix

- **SmartRecruiters Public Feed URLs (`core/platforms/ats_secondary/client.py`, `core/platforms/ats/smartrecruiters.py`)**:
  - Updated `smartrecruiters_feed()` to emit interactive `https://jobs.smartrecruiters.com/{company}/{id}` URLs instead of JSON API endpoints, and added `_normalize_smartrecruiters_url()` in `smartrecruiters.py` so legacy queued `api.smartrecruiters.com` URLs resolve seamlessly.
  - Added `#st-apply`, `a[href*="oneclick-ui"]`, OneClick UI multi-step `footer-next` transition, and `<oc-button>`/`<spl-button>` submit selectors.

## [1.0.30] — 2026-12-21

### Live run reliability fixes (ATS SmartRecruiters routing, start-date phrasing, clean supervisor exit)

- **ATS Overflow Unified Routing (`scripts/run.py`)**:
  - Updated `run_ats()` to validate `ats_kind` via `core.direct.ats.is_supported_ats()` so queued `smartrecruiters` jobs execute alongside Greenhouse, Lever, Ashby, Workable, and Teamtailor.
- **Availability Phrasing (`core/common/form_filler.py`)**:
  - Added `"when could you start"` to the immediate-availability rule (eliminating `"N/A"` fill-ins on ZipRecruiter modals).
- **Supervisor Exhaustion Exit (`scripts/ops/supervise.py`)**:
  - Stopped wasted 15-attempt retry loops when a runner exits cleanly with zero pending items (`no pending wellfound jobs in queue` / `overflow ats items are already completed`).

## [1.0.29] — 2026-12-21

### Live form-filler upgrades, Teamtailor Stimulus dropdowns & MyGreenhouse profile forwarding

- **Teamtailor Stimulus Dropdown Support (`core/platforms/ats/teamtailor.py`, `core/common/form_filler.py`)**:
  - Added `_fill_teamtailor_dropdowns()` to answer Teamtailor `data-common--dropdown-target="hiddenInput"` Stimulus controls via `trigger-dropdown` menu selection.
  - Upgraded `_EMPTY_REQUIRED_JS` in `core/common/form_filler.py` to inspect outer question wrappers and validation attributes instead of returning bare `"INPUT"` for hidden Stimulus backing inputs.
- **Screening Answer & Option Matching (`core/common/form_filler.py`, `core/platforms/mygreenhouse/driver.py`)**:
  - Extended `_option_matches()` numeric range and `N+` year matching beyond `"3"` to any numeric years string (`"4-6 years"`, `"3+ years"`, en/em-dash ranges).
  - Added privacy statement / candidate privacy acknowledgement rules and onboarding/start-date availability matching (`available to onboard`, `earliest start date`).
  - Passed candidate `profile` into `generate_cover_letter()` inside `core/platforms/mygreenhouse/driver.py`.

## [1.0.28] — 2026-12-21

### Shared discovery distribution, SmartRecruiters ATS driver, combobox city isolation & runner modularization

- **Shared Public Job Discovery Catalog & Per-Candidate Distribution (`core/candidates/discovery_store.py`, `scripts/ops/candidates.py`, `scripts/web/web_server.py`)**:
  - Added canonical URL normalization (`utm_*`, `ref`, fragment stripping), deterministic `sha256` deduplication (`compute_shared_job_key()`), expired posting detection, and ATS auto-classification into `shared_jobs` / `shared/public_jobs/catalog.json`.
  - Added deterministic preference matching (`matches_candidate_preferences()`) and idempotent isolated queue distribution (`distribute_shared_jobs()`) writing per-candidate `discovery_queue.jsonl` and supported-ATS `ats_overflow.jsonl` without cross-candidate PII sharing, plus CLI (`shared-ingest`, `shared-distribute`) and fail-closed admin routes (`GET /api/shared-jobs`, `POST /api/shared-jobs/ingest`, `POST /api/shared-jobs/distribute`).
- **SmartRecruiters ATS Driver (`core/platforms/ats/smartrecruiters.py`, `core/direct/ats.py`, `core/direct/engine.py`, `core/platforms/ats/overflow.py`)**:
  - Promoted SmartRecruiters to a supported ATS driver with core candidate input population, `fill_form_fields` resume/question wiring, validation error extraction, and confirmation verification, covered by Playwright Chromium fixture tests.
- **P0 Residual City Hardcoding Removal (`core/common/form_filler.py`)**:
  - Eliminated residual hardcoded `"Mumbai"` fallback strings in location combobox typing (`core/common/form_filler.py`), deriving keyboard queries strictly from `profile["city"]` / answer values; verified in Chromium with a non-owner candidate (`Austin`).
- **Orchestrator Modularization (`core/runner/workers.py`, `scripts/run.py`)**:
  - Extracted shared card-board loops, LinkedIn, MyGreenhouse, aggregator runners, config loaders, and title filters from `scripts/run.py` (`1,930 → 1,379` lines) into `core/runner/workers.py` with preserved public symbol exports.

## [1.0.27] — 2026-12-18

### P0 isolation remediation, admin auth, resume onboarding, scheduling & Teamtailor/Workable ATS

- **P0 Browser CDP & Profile-Gate Isolation (`core/common/browser.py`, `core/profile/gate.py`, `scripts/run.py`)**:
  - Updated `get_context()`, `ensure_chrome_open()`, `_ensure_page_target()`, and `is_chrome_running()` to resolve `MK_CDP_PORT` via `resolve_cdp_port()` cleanly instead of defaulting to `9222`, plus added `verify_cdp_profile_ownership()` to block accidental cross-candidate attachment on POSIX.
  - Threaded candidate `profile_dir`, `cdp_port`, and isolated `logs/profile_status.json` cleanly from `scripts/run.py` into `ensure_platform_profile()` and every platform runner (`wellfound`, `ziprecruiter`, `indeed`, `mygreenhouse`, `ats`, `dice`, `builtin`, `linkedin`, `aggregator`), plus isolated `ats_overflow.jsonl` paths.
- **P0 Driver-Level Company Guard & Wellfound Bio Isolation**:
  - Added explicit `csv_path` parameter propagation to `apply_to_job()` / `apply_from_search_pages()` / `apply_overflow_item()` across `wellfound`, `indeed`, `ziprecruiter`, `mygreenhouse`, and `ats/overflow` so Candidate B is never blocked by Candidate A's ledger.
  - Removed owner biography hardcoding (`Wipro`, `Citibank`, `HSBC`) from `_wellfound_builtin_fallback()` for non-owner candidates and forwarded candidate `profile` into `answer_questions()` and `generate_cover_letter()`.
- **P0 Candidate ID Ownership (`core/candidates/storage.py`, `migration.py`)**:
  - Permanently reserved `MK-0001` for `is_owner=True`; non-owner onboarding starts at `MK-0002` even before owner migration. Added `preview_owner_migration()` and migrated `logs/profile_status.json`, `logs/career_cache.json`, and `logs/cover_letters/`.
- **P0 Private Admin Authentication, Vite Subpath Fix & Responsive Dashboard (`scripts/web/web_server.py`)**:
  - Private routes (`/dashboard`, `/api/candidates*`, `/api/control`, `/api/milestone`, `/api/overview`, `/api/applications`) now fail closed (`401` / `/login` redirect) unless authenticated via `MK_ADMIN_TOKEN` / `$MK_DATA_DIR/.admin_token` (`Bearer`, `X-Admin-Token`, or 8h HMAC `HttpOnly; SameSite=Strict` cookie).
  - Stripped `/mk-autoapply/` asset prefix in `_send_static()` with explicit `404` for missing static files (fixing local blank React showcase rendering).
  - Completed `/dashboard` UI (Add, Edit Profile/Preferences/Answers, Upload & Extract Resume, Schedule Editor, Dry Run, Start Authorized, Pause/Resume/Stop, Archive/Restore, Delete with confirm, Reports/Export) with `0px` horizontal overflow across `390px–1440px`.
- **Preferences, Resume Parsing, Multi-Candidate Scheduler & Teamtailor/Workable ATS**:
  - Connected `preferences.json` (`target_roles`, `daily_limit`, `excluded_employers`, `allowed_platforms`, `target_countries`, `remote_only`) into `scripts/run.py` via `apply_candidate_preferences()`.
  - Added pure-Python PDF/DOCX onboarding extractor (`core/candidates/resume_parser.py`) with untrusted directive sanitization.
  - Added SQLite-persisted `candidate_schedules` and fair timezone/cap scheduler (`core/candidates/scheduler.py`, `scripts/ops/routine.py --multi-candidate`).
  - Implemented `core/platforms/ats/teamtailor.py` (`SUPPORTED_ATS` + `overflow.py` + Direct Career Apply wiring) and strengthened `core/platforms/ats/workable.py` validation & `[data-ui="application-success"]` detection.

## [1.0.26] — 2026-12-18

### Multi-candidate architecture, isolation, performance & Ashby reliability

- **Multi-candidate package (`core/candidates/`)**:
  - Added immutable `CandidateContext` (`MK-XXXX` ID validation, path-traversal guards, isolated profile/answers/resumes/queues/claims/evidence/browser paths, `can_submit()` dry-run gate restricting non-owner candidates until explicitly authorized, per-candidate `STOP` support).
  - Added SQLite-backed `CandidateRegistry` (`registry.sqlite` in `$MK_DATA_DIR` / `../mk-autoapply-data`, strict `0o700`/`0o600` permissions, atomic writes, `shared_jobs` discovery schema, resume upload validation, zip export, readiness scoring).
  - Added reversible, idempotent owner migration (`migrate_owner_to_mk0001` & `rollback_owner_migration` preserving repository originals and pre-migration backups) + management CLI (`scripts/ops/candidates.py`) and `--candidate` / `--data-dir` wiring in `scripts/run.py`.
- **Removed hardcoded owner fallbacks**:
  - Stripped implicit repo-root `./resume.pdf` / `profile.json` / `"India"` / `"Pune, Maharashtra, India"` / `"Navi Mumbai"` / owner-only rule assumptions across `core/common/resumes.py`, `core/common/cover_letters.py`, `core/common/form_filler.py`, `core/profile/payload.py`, `core/platforms/mygreenhouse/driver.py`, and `core/platforms/ziprecruiter/driver.py`; missing non-owner facts cleanly return `None` instead of fabricating.
- **Engine performance optimization (`core/common/answers.py`, `core/common/queue_state.py`)**:
  - Added mutation-safe normalized answer index caching and import-time canonical intent normalization (`answer_lookup_500rules_500queries_ms`: `452.09 ms → 11.99 ms`, ~37.7x speedup; `resolve_field_answer_500queries_ms`: `851.81 ms → 68.39 ms`, ~12.4x speedup).
  - Added `stat()` change detection, $O(1)$ set membership, and `batch()` deferred atomic flushing to `QueueState`.
- **Ashby confirmation & validation fix (`core/platforms/ats/ashby.py`)**:
  - Added early inline validation banner detection and broadened receipt patterns/confirmation path checks (`/submitted`, `/confirmation`, `/thank-you`) with strict pre-submit baseline protection.
- **Private Multi-Candidate Admin Console & API (`scripts/web/web_server.py`)**:
  - Added `/api/candidates`, `/api/candidates/<id>`, `/api/candidates/<id>/action` (`pause`, `resume`, `stop`, `unstop`, `archive`, `verify_readiness`, `export`), `/api/candidates/<id>/report`, and scoped `?candidate=` queries on `/dashboard` while keeping public `web/dist/` builds PII-free.
- **Tests & Docs**:
  - Documented `MK_DATA_DIR` in `.env.example` and added `docs/MULTI_CANDIDATE.md`; added `tests/test_multi_candidate.py` (7 isolation/migration/CLI/API tests) and Ashby Playwright browser integration test (`tests/test_browser_integration.py`). Suite: **247 tests**.

## [1.0.25] — 2026-12-18

### Code quality, false-positive prevention, security hardening & workspace hygiene

- **Direct Career Apply confirmation baseline** (`core/direct/generic.py`):
  - Upgraded `apply_generic_form` to capture pre-submit confirmation baselines via
    `capture_submission_baseline` and require newly appeared confirmation wording or a
    thank-you/confirmation URL transition before recording `submitted`, preventing
    pre-existing page phrases from causing false-positive confirmations.
- **Static analysis, dead code & security hardening** (`core/common/company_guard.py`,
  `core/direct/{ats,generic,resolver}.py`, `core/platforms/{builtin,dice,indeed,mygreenhouse,simplyhired,ziprecruiter}`,
  `core/profile/payload.py`, `scripts/run.py`, `scripts/tools/portal_submit.py`):
  - Removed unused imports (`F401`) and dead local variables/helpers flagged by Ruff and Vulture.
  - Enforced explicit `http`/`https` scheme validation before `urllib.request.urlopen` calls
    and added `usedforsecurity=False` to non-cryptographic SHA-1 dedupe digests (zero Bandit
    medium/high findings).
- **Test determinism & workspace cleanup** (`tests/test_core.py`, `tests/test_direct_career.py`,
  `scripts/ops/cleanup.py`, `tests/test_cleanup.py`, `Makefile`):
  - Isolated `STOP`-sensitive runner tests into temporary working directories so tests pass
    reliably even when production automation is paused.
  - Added `scripts/ops/cleanup.py` (with `make clean` and `--dry-run` default) to safely
    remove empty directories (`backups/`), Python/tool caches, expired `company_claims`, stale
    run/probe logs, and oversized debug dumps without touching ledger, profile, answer bank,
    or screenshot evidence.

## [1.0.24] — 2026-12-18

- Routine target back to **100/platform** (cron wrapper `MK_ROUTINE_TARGET=100`,
  `routine_tick.sh` default 100).
- Indeed widened (most important platform): `indeed.easily_apply_only: false` so offsite
  employer jobs (fresh companies) reach the direct-career engine, and 8 extra search
  queries added (AI Solutions Engineer, AI Automation Engineer, Full Stack AI Engineer,
  AI Research Engineer, Applied AI Engineer, Computer Vision Engineer, Deep Learning
  Engineer, Data Scientist). Today Indeed showed 0 submissions from 623 rows — 306
  company_already_applied, 272 unavailable_offsite_ats — the wider net targets new
  companies only.

## [1.0.23] — 2026-12-18

### UAE / Dubai expansion kick-off

- Indeed UAE (ae.indeed.com) live: fresh AE discovery (`discover_indeed.py --country AE`
  over AI Engineer / ML / LLM / Generative AI / AI Developer / Data Scientist keywords,
  Dubai + Remote) added 25 jobs to `queue/portal_indeed_ae.jsonl` (now 36);
  `scripts/run.py --platform indeed --send --region AE` runner started.
- New `scripts/tools/discover_naukrigulf.py`: browser-rendered NaukriGulf discovery
  (parses `a.info-position` cards, extracts jid/location/company from the URL), AI-title
  filter, dedupe, writes `queue/portal_naukrigulf.jsonl`. First run: 87 cards scanned,
  **30 AI/ML jobs queued** (Dicetek LLC, Dyson, … Dubai).
- NaukriGulf apply/profile is login-gated: "Easy Apply" does nothing without a
  NaukriGulf session, saved logins vault is empty, and registration needs email/phone
  OTP → blocked until the user logs in once in the automation Chrome.
- Tests: `tests/test_naukrigulf.py` (3 tests).

## [1.0.22] — 2026-12-18

### One attempt per company — never open the same company twice

- `core/common/company_guard.py`: new `company_already_attempted` block. Any row where the
  application page/form was actually opened burns the company (all applied rows; `failed`
  rows except browser/tab infrastructure faults; `skipped` rows that reached the form —
  unanswered required question, validation, no submit button, modal incomplete, captcha,
  cover-letter-only, already applied). Discovery-level skips (`unavailable_offsite_ats`,
  `red_qualification_blocker`, `portal_no_apply_control`, `company_in_progress`,
  `requisition_*`) and `dry_run` do not burn the company. `already_applied` skips now count
  as applied.
- Fixes Stripe-style hammering: Stripe had 236 ledger rows (152 failed `form_not_ready`,
  84 `no_submit_button`), 0 submissions, re-opened every ~30 s by the ATS runner. Stripe and
  ~1,035 other once-attempted companies are now permanently closed;
  `guard_reason("Stripe…") == "company_already_attempted"`.
- New helpers `is_company_attempted` / `find_attempted_match`; `ATTEMPTED_REASON` added to
  `BLOCK_REASONS` so `run.py` marks those queue items completed.
- Live ledger after rebuild: 2,169 applied company ids, 3,195 attempted company ids
  (1,026+ extra companies closed); `ats_overflow` queue 3,021 open → 2,560 now blocked,
  461 still open. 762 companies had ≥10 attempts before this fix.
- Docs: `docs/OPERATIONS.md` updated. Tests: `tests/test_company_guard.py` extended for
  attempted semantics (23 tests); full suite 233 OK.

## [1.0.21] — 2026-12-18

### Mandatory one company = one application (hardened)

- `core/common/company_guard.py`: restores and hardens the mandatory company-level gate.
  A company with any applied row (`submitted`, `submission_unknown`, `needs_review`,
  ambiguous submit) is permanently closed for every other role/URL/platform →
  `company_already_applied`. Identity matches on **any** of: normalised company name,
  company root domain from the URL or `company_domain` (`dom:stripe.com`), or the ATS slug
  embedded in the URL (`name:stripe` from `boards.greenhouse.io/stripe/...`,
  `jobs.lever.co/stripe/...`, `jobs.ashbyhq.com/stripe/...`, `apply.workable.com/...`,
  Teamtailor/Workday/BambooHR subdomains). Requisition-level checks still apply on top
  (`requisition_already_applied`).
- Claims are per company (`logs/company_claims/<company>.json`) — no concurrent second
  role at the same company. `is_block_reason()` helper; `run.py` marks completed for both
  block reasons.
- Driver guard calls now pass URL/title so domain/slug identity is used everywhere
  (Indeed, ZipRecruiter, Wellfound, MyGreenhouse, ATS overflow).
- Profile upgrade: Indeed profile adapter polls for client-rendered content instead of a
  fixed 3.2 s wait (was reporting a false `incomplete` → profile gate blocked Indeed);
  `profile_setup --platform all --send` → 4/7 ready again (wellfound, ziprecruiter,
  indeed, mygreenhouse).
- Direct Career Apply: Wellfound offsite links now also go through the direct engine
  (new tab, company-claimed, ledger row + counts) before the legacy overflow record.
- Tests: `tests/test_company_guard.py` rewritten for the mandatory policy (19 tests);
  `tests/test_core.py` isolates two tests from the live ledger; suite 229 OK.

## [1.0.20] — 2026-12-18

### Direct Career Apply

- New package `core/direct/`:
  - `ats.py` — central ATS detection for 18 vendors (Greenhouse/MyGreenhouse, Lever, Ashby,
    Workable, Workday, SmartRecruiters, iCIMS, BambooHR, Jobvite, Teamtailor, Recruitee,
    Breezy, JazzHR, Personio, SuccessFactors, Oracle) plus `custom`; URL and HTML-embed
    fingerprints; `SUPPORTED_ATS` reflects real drivers only.
  - `matching.py` — normalised title comparison (AI≈Artificial Intelligence,
    GenAI≈Generative AI, Full-Stack order-insensitive), requisition-id extraction,
    outcomes EXACT_MATCH / VERIFIED_MATCH / AMBIGUOUS_MATCH / NOT_FOUND / EXPIRED.
  - `resolver.py` — career-target resolution in priority order (external URL → explicit
    career URL → verified company cache → company-domain career-page probe → portal
    fallback) with a persistent cache (`logs/career_cache.json`) and host-scoped domain
    verification.
  - `generic.py` — generic form handler for custom career pages (shared form filler,
    CAPTCHA-aware, confirmation-text verification, `needs_review` instead of guessing).
  - `engine.py` — dispatches a resolved target to Greenhouse/Lever/Ashby/Workable drivers
    (or generic handler), annotates `ats`, `direct`, `application_method`, `match_status`,
    `vocab_status`; config from `direct_career:` YAML or env vars.
  - `statuses.py` — 16-status direct-career vocabulary mapped to the ledger status column.
- Wired in: Indeed offsite jobs (`apply_from_search_pages`) now open the employer page and
  run the direct engine instead of skipping `unavailable_offsite_ats`; the ATS overflow
  router delegates classification to the central detector and tries the generic handler for
  unknown career sites.
- Config: `direct_career:` section in `config.example.yaml` / `config.yaml`.
- Docs: `docs/DIRECT_CAREER_APPLY.md`; README feature row.
- Tests: `tests/test_direct_career.py` (17 tests; suite 228 OK).

## [1.0.19] — 2026-12-18

### Form-filling reliability fixes across MyGreenhouse, ZipRecruiter & Lever

- **Portaled `react-select` menus & MyGreenhouse fixes** (`core/common/form_filler.py`):
  - Extended `_menu_options(scope, page=None, cb_id="")` to resolve `#<prefix>-listbox` and
    `.select__menu:visible` portals mounted onto `document.body` outside scoped top-level form
    locators such as MyGreenhouse's `form#application-form`, while strictly keeping
    `FrameLocator` iframe embeds isolated.
  - Guarded file uploads in `fill_form_fields` so `input#cover_letter` / already-populated file
    inputs never receive duplicate resume uploads.
  - Added `"state do you live in"` / `"state in which you live"` to the US-state out-of-country
    guard (`Outside US (India)`).
- **ZipRecruiter combobox & dial-code matching** (`core/platforms/ziprecruiter/driver.py`,
  `core/common/form_filler.py`):
  - Added `zr_combobox_selected` to detect closed-trigger typeahead selections committed directly
    into `<button role="combobox">` text (fixing false `Phone Country Code` skips), plus
    `ArrowDown`/`Space`/`Enter` Radix trigger fallbacks.
  - Normalized parenthesized dial codes (e.g. `(+1)`) bidirectionally inside `_option_matches`.
- **US right-to-work statement intent rule** (`core/common/answers.py`):
  - Added `right to work in the (?:united states|usa|us)` to the US work-authorization intent
    matcher so multi-option statement prompts resolve cleanly from the verified answer bank.
- **Lever location autocomplete & upload order** (`core/platforms/ats/lever.py`):
  - Extracted `_fill_lever_location` to type `input[name="location"]` after resume upload and
    click `.dropdown-results .dropdown-location:visible`, preventing Lever's async resume parser
    from wiping `Current location ✱`.
- **Regression tests** (`tests/test_mygreenhouse.py`, `tests/test_modal_repair.py`):
  - Added 5 unit tests covering portaled `react-select` fallback vs iframe isolation, cover-letter
    file-input skipping, US-state phrasing, bidirectional phone dial-code matching, closed
    typeahead combobox detection, US right-to-work phrasing, and Lever location prefill.

## [1.0.18] — 2026-12-17

### Engineering stabilization — confirmation lifecycle, silent-failure elimination, browser CI, performance & frontend QA

- **Greenhouse & cross-driver confirmation lifecycle** (`core/common/lifecycle.py`,
  `core/platforms/ats/{greenhouse,lever,ashby,workable,linkedin}.py`,
  `core/platforms/mygreenhouse/driver.py`, `core/platforms/ziprecruiter/driver.py`,
  `core/platforms/indeed/driver.py`, `core/platforms/{builtin,dice}/driver.py`):
  - Incorporated PR #1 (`fix/greenhouse-confirmation-ci`) Greenhouse form-readiness check,
    explicit `(PlaywrightError, OSError)` resume-upload failure reporting, differential
    post-submit confirmation verification, and verification-before-confirmation ordering.
  - Eliminated blind `"submitted"` returns in `builtin`, `linkedin`, and `ziprecruiter`
    (`_submit_opened_modal_or_verify` fallback) and added pre-submit baseline diffing
    across ATS and portal drivers so pre-existing confirmation text and URL query
    parameters never produce false positives.
  - Added `submission_unknown` and `needs_review` statuses to `core/common/logger.py`
    `VALID_STATUSES` and `core/common/company_guard.py` / `core/common/retry_policy.py`
    so ambiguous outcomes are permanently excluded from automatic retries.
- **Form filling, orchestrator & observability** (`core/common/form_filler.py`,
  `core/common/locks.py`, `core/common/retry_policy.py`, `core/common/metrics.py`,
  `scripts/run.py`, `scripts/ops/summary.py`):
  - Required file-upload failures and verified-fill failures no longer pass silently.
  - Extracted lock management (`locks.py`), ATS retry exclusion (`retry_policy.py`), and
    ledger/event metrics (`metrics.py`, `summary.py --metrics`) from `scripts/run.py`.
  - Added PII/secret-redacting structured JSONL event logging (`log_event`).
- **Performance optimizations & benchmarks** (`core/common/answers.py`,
  `core/common/company_guard.py`, `scripts/ops/benchmark.py`):
  - Skipped `SequenceMatcher` scanning when `fuzzy_threshold >= 1.0` and added
    `quick_ratio` pre-filtering (~69× speedup on 50× protected-question lookups).
  - Replaced linear O(N) scan in `company_guard.find_requisition_match` with cached O(1)
    indices (~67× speedup on 200 lookups over 10,000 ledger rows).
- **Playwright Chromium tests, CI & frontend lint** (`tests/test_greenhouse_browser.py`,
  `tests/test_browser_integration.py`, `tests/test_lifecycle_and_metrics.py`,
  `.github/workflows/ci.yml`, `web/eslint.config.js`, `docs/SETUP_AND_CONFIG.md`):
  - Added 11 local HTML fixture Playwright Chromium integration tests and 7 lifecycle/metrics
    unit tests (196 tests total).
  - Fixed `secrets-guard` false-positive on `logs/.gitkeep`, added Ruff, Mypy, `pip-audit`,
    Playwright Chromium tests, `npm run lint`, and secret-literal scanning to CI.
  - Added `web/eslint.config.js` and resolved all 13 ESLint errors in `web/src/`.

## [1.0.17] — 2026-12-18

### International platform expansion — capability registry + The Hub discovery adapter

- `core/common/platform_registry.py` + `scripts/ops/platform_matrix.py` — researched
  capability matrix for every URL in the international-expansion brief (20 entries /
  26 URLs): Glassdoor UK·NZ·FR, Indeed IN·AE·SG·GB, SimplyHired CA·US, NaukriGulf,
  Jobsora, AllLocalJobs, InfoJobs, Malt, Just Join IT, Useme, Hoofdkraan, Freelancer.nl,
  Airtasker, SEEK AU, The Hub, Glints, Tech in Asia, 99Freelas, Workana, Clutch.
  Each entry records category (A–H), countries, languages, auth, workflow, adapter
  path, verified status (live_discovery_verified / implemented /
  discovery_adapter_pending / externally_blocked / directory_only) and the dated probe
  evidence. Freelance/directory platforms carry proposal/prospect targets and are
  excluded from application counts. Writes `logs/platform_matrix.{md,json}`.
- **The Hub adapter** (`core/platforms/thehub/client.py`, `scripts/tools/discover_thehub.py`):
  listing cards parsed from `thehub.io/jobs?search=` (curl_cffi Chrome TLS), detail
  pages parsed via schema.org JobPosting JSON-LD, target-role filter, cross-source
  dedupe vs the ledger, queue `queue/portal_thehub.jsonl`. Live-verified 2026-12-18:
  fetched=13 unique=11 role-matched=2 new=2 queued.
- Routine runs The Hub discovery alongside HiringCafe each tick
  (`thehub discovery: queued N -> portal_thehub.jsonl`).
- Research findings recorded: SEEK 403 + partner-credential API (externally blocked);
  Glints `/api/graphql` POST reachable unauthenticated (schema pending); Just Join IT
  API 404, data in Next.js RSC payload (~1330 AI offers); NaukriGulf/InfoJobs JS-rendered
  listings; Useme/Airtasker Cloudflare 403; Malt/Workana/99Freelas/Clutch/freelancer.nl
  are freelance/directory surfaces — no auto-proposals or auto-bids.
- Tests: `tests/test_intl_registry.py` (registry integrity + The Hub parsers); suite
  178 OK.

## [1.0.16] — 2026-12-17

### Requisition-level dedupe, 500-per-platform milestone dashboard, Wellfound review list, HiringCafe discovery

- `core/common/company_guard.py` — policy change (supersedes the 2026-12-15
  one-application-per-company rule): multiple distinct roles at one company are allowed;
  duplicates are prevented per **requisition** via platform job id, canonical URL
  (tracking params/www stripped), ATS requisition ids (gh_jid, /jobs/<id>, Lever/Ashby
  UUID) or normalised company + title. Claims are per requisition
  (`company__<hash>.json`), release matches by identity and scans own-pid claims. Skip
  reasons are now `requisition_already_applied` / `requisition_in_progress`;
  `applied_companies`/`is_company_applied` remain reporting-only. All run.py and
  ZipRecruiter/Indeed call sites pass title/url/job_id.
- `core/common/milestones.py` + `scripts/ops/milestone.py` — 500-per-platform milestone
  accounting from `applications.csv`: unique confirmed only (duplicate ledger rows never
  double-counted), `ats` rows attributed to greenhouse/lever/ashby by URL,
  `mygreenhouse` → greenhouse, discovery-only platforms flagged, today/7-day windows,
  duplicates-prevented, pending, recoverable failures, main failure reason, operational
  status (Working / Partially Working / Externally Blocked / Discovery Only) and
  milestone status (Not Started / In Progress / Target Achieved / Target Blocked).
  Writes `logs/milestone.json` + `logs/milestone.md`.
- `scripts/web/web_server.py` — new `GET /api/milestone`, `GET /dashboard` (self-contained
  table UI with Start all / Pause all / Resume all / per-platform Start) and
  `POST /api/control` (fixed safe actions only; never touches STOP, never withdraws).
- `core/platforms/wellfound/driver.py` + `scripts/ops/wellfound_active_apps.py` —
  read-only `list_ongoing_applications()` and a review list (`logs/wellfound_active_apps.{json,csv}`)
  of the account's 281 active Wellfound applications so old ones can be considered for
  withdrawal (nothing is withdrawn automatically).
- `scripts/ops/routine.py` — every routine tick now runs one HiringCafe discovery pass
  (`scripts/tools/discover_hiringcafe.py`) and reports the funnel line; discovery only.
- Tests: `tests/test_company_guard.py` rewritten for requisition semantics,
  `tests/test_milestones.py` added (suite 168 OK).

## [1.0.15] — 2026-12-17

### Supervisor backs off on platform-level blocks

- `scripts/ops/supervise.py`: when a run submits nothing new and its log shows a
  platform-level block ("Wellfound active-app cap reached" / "Wellfound security check —
  pausing" / `security_check`), the supervisor exits and waits for the next routine tick
  instead of re-launching the runner 15 times in quick succession against the blocked
  site.

## [1.0.14] — 2026-12-17

### Screening rules + ZipRecruiter combobox activation

- `core/common/form_filler.py`:
  - Residence-scoped authorization ("In the country you reside in, are you currently
    authorized to work there?") now answers **Yes** (resides in India; the bank's
    "Are you legally authorized to work in India?" is Yes). The blanket
    "authorized to work… → No" rule still applies to US/other-country questions.
  - "Do you currently work at/for <company>?" now answers No for any other company and
    Yes only for the candidate's current company (Independent AI & Digital Solutions).
- `core/platforms/ziprecruiter/driver.py`:
  - The same residence-authorization rule is applied in `_resolve_modal_answer` (it runs
    before the shared resolver and had been answering No).
  - A combobox that does not expand after a click is retried with keyboard activation
    (focus + Enter) and the option list is polled for up to ~2.6s instead of ~1.5s.
  - The "Country" combobox next to the Phone field resolves to "United States" when the
    phone number is +1 (it was being answered "India" from the residence Country key).
- Tests: `tests/test_modal_repair.py` answer-rule cases (suite 154 OK).

## [1.0.13] — 2026-12-17

### Answer-bank fuzzy lookup no longer confuses field topics

- `core/common/answers.py`: fuzzy matching ("email address" ~ "Mailing Address" scored 0.857
  > 0.85) returned the candidate's location for every Email Address field — including inside
  ZipRecruiter's saved contact block, which then re-prefilled the wrong value on every modal.
  `_fuzzy_topic_ok` now requires both question and bank key to name the same topic for
  distinct fields (email, phone, LinkedIn, GitHub, portfolio/URL, zip/postal, salary,
  first/last name, city, country, address). `Email Address` now resolves to the profile
  email.
- `core/platforms/ziprecruiter/driver.py`: the custom-modal diagnostic now records the job
  URL alongside the dumped fields.
- Tests: `tests/test_modal_repair.py` fuzzy-topic guard cases (suite 150 OK).

## [1.0.12] — 2026-12-17

### Wellfound block/cap handling + ZipRecruiter start-date & prefill repair

- Wellfound (`core/platforms/wellfound/driver.py`, `scripts/run.py`):
  - A GraphQL 403/429 HTML "Security Check" (DataDome) body now returns `status: "blocked"`
    and the runner pauses Wellfound for the rest of that run (logged as a security-check
    skip) instead of firing the remaining queue at a challenge page and logging dozens of
    failures. Other platforms keep running.
  - "Sorry, you've reached the maximum number of active applications" now returns
    `status: "cap"` (logged as skipped `wellfound_active_application_cap`, not failed).
    When the account is at/over Wellfound's 275 active-application cap the runner allows
    one probe submit and then switches straight to read-only offsite-ATS harvesting.
  - Harvesting now happens before the company claim, so harvested (never submitted) jobs no
    longer leave 30-minute company claims behind that block that company on other platforms.
- ZipRecruiter (`core/platforms/ziprecruiter/driver.py`):
  - Start-date screening questions (`available_start_date`, `date_available`, `startDate`,
    "When can you start?", "Date available", "Earliest start date?", "Today's Date") are
    date-picker inputs that reject the free-text "Immediately" and silently block Continue
    (the top `custom_modal_fields` cause, 155 dumps). They now get today's date in
    MM/DD/YYYY (with ISO / 2-digit-year fallbacks, verified by input read-back).
  - A pre-filled contact field no longer suppresses a correction: the modal's Email Address
    input has carried the location string "Pune, Maharashtra, India", which was skipped
    because it was non-empty. Seeded Email/Phone/Name/Address/LinkedIn/Portfolio fields
    whose value does not match the verified answer are now rewritten.
  - New pure helpers `zr_date_question_kind`, `zr_date_candidates`, `zr_seed_matches_answer`
    for testing; Wellfound exports `is_security_check_body`.
- Tests: `tests/test_modal_repair.py` added (suite 148 OK).

## [1.0.11] — 2026-12-16

### ZipRecruiter resolver delegates to the shared resolver

- `core/platforms/ziprecruiter/driver.py`: `_resolve_modal_answer` now falls back to the
  shared `resolve_field_answer` (guards, policy rules, Yes/No repair, profile, answer bank)
  before the raw bank lookup, so clearance ("None" bug), citizenship, visa-status and
  residence questions get the same answers as every other platform instead of skipping.
- Tests: 141 OK.

## [1.0.10] — 2026-12-16

### Answer-loop round 4

- `core/common/form_filler.py` deterministic rules:
  - TS/SCI / SCI-access eligibility ("Are you eligible to obtain and maintain SCI access…") → No,
    placed before the answer-bank lookup so the guarded clearance question no longer
    resolves to the literal string `None` (fixes the lone MISMATCH row).
  - "Do you have experience in the insurance industry?" → No.
  - "within a N mile radius" / "within N miles of <office>" → No (candidate is in India).
  - Mandarin/Cantonese proficiency questions → No (English-fluent only).
  - "sms consent" added to the consent-decline list → No.
- Tests: `tests/test_answer_loop.py` round-four cases (suite 141 OK).

## [1.0.9] — 2026-12-15

### Answer-loop round 3

- `core/common/form_filler.py` deterministic rules: "Race (…how you identify…)" self-ID
  phrasing → Asian, `Years of Work Experience` → 3, "which programming language(s)" →
  Python, military service → No, relatives/household members working → No, "How soon can
  you join?" → Immediately, "Which cloud platform … (AWS, Azure, or GCP)" → Azure.
- `_yes_no_repair`: "Are you from <country>" and citizen/permanent-resident questions
  answer Yes/No from the profile country; export-control declarations are explicitly never
  auto-answered (guard preserved).
- Essay keywords: "influence your decision to apply", "what types of agents",
  "dream project".
- `scripts/ops/answer_loop.py`: prose answers to "Can you explain / describe…" questions
  are no longer flagged as Yes/No mismatches.
- Tests: `tests/test_answer_loop.py` round-three cases (suite 140 OK).

## [1.0.8] — 2026-12-15

### One company, one upload — stricter key + cross-runner claim

- `core/common/company_guard.py`: company key is now compact (punctuation, spaces,
  legal suffixes incl. PBC/PC, trailing digits removed): "Scale AI" == "Scaleai" ==
  "SCALE-AI, Inc.", "Talkdesk2" == "Talkdesk".
- New cross-process claim (`logs/company_claims/<key>.json`, O_EXCL, 30-minute TTL,
  re-entrant within one pid, reclaimed when the owner pid is dead): two runners working the
  same company at the same moment can no longer both submit — the loser logs a
  `company_in_progress` skip. Claims are released when an attempt ends without a
  submission.
- Wired through `scripts/run.py` (Wellfound, ATS, card boards, MyGreenhouse, Indeed and
  ZipRecruiter result callbacks) and the Indeed / ZipRecruiter search loops.
- Tests: `tests/test_company_guard.py` (11 tests; suite 139 OK).

## [1.0.7] — 2026-12-15

### One application per company (never twice)

- `core/common/company_guard.py`: normalised company set from `applications.csv` where
  `status == submitted` or the submit outcome is ambiguous (`captcha_after_submit`,
  `ashby_unknown_result_after_submit`, `ashby_no_confirmation`,
  `unknown_result_after_submit`, `timeout_after_submit`). Names normalise case,
  punctuation, parentheticals and legal suffixes (Inc, LLC, Ltd, Corp …); the set is
  memoised by ledger mtime/size.
- Enforced on every platform path, before the browser navigates: `scripts/run.py`
  (Wellfound, ATS, card boards, MyGreenhouse), `core/platforms/indeed/driver.py`
  (search loop and `apply_to_job`), `ziprecruiter/driver.py` (search loop, modal submit),
  `wellfound/driver.py`, `mygreenhouse/driver.py`, `core/platforms/ats/overflow.py`.
  Skipped rows are logged with reason `company_already_applied` and marked completed.
- Tests: `tests/test_company_guard.py`. Docs: `docs/OPERATIONS.md` § 5.

## [1.0.6] — 2026-12-15

### Answer-loop round 2

- `core/common/form_filler.py`: new deterministic rules — `polygraph` (N/A), multi-GPU
  LLM training (No), "source of your right to work" (Require Visa Sponsorship), "live near"
  (No), 18+ age check (Yes), bare "EXPORT COMPLIANCE" (Yes), attendance requirement (Yes),
  "based and plan to work from <country>" (No outside India), backend languages & frameworks
  summary, Indeed "Employers can find you" visibility prompt (Yes).
- `_yes_no_repair`: "Do you currently live in …" / reside / based / located questions now
  resolve Yes/No from the profile's country instead of leaking the city value.
- `scripts/ops/answer_loop.py`: a URL answer (GitHub link) is no longer flagged as a
  Yes/No mismatch.
- Essay keywords: validation, contribution, RAG applications, backend frameworks.
- Tests: `tests/test_answer_loop.py` round-two cases (128 tests OK).

## [1.0.5] — 2026-12-15

### Answer-gap loop + deterministic rule upgrades

- `scripts/ops/answer_loop.py` (+ `logs/answer_upgrade.md`): ranks every blocking screening
  question from the ledger against `resolve_field_answer`, splitting OPEN / MISMATCH
  (resolver value cannot satisfy the question's options) / COVERED. `tests/test_answer_loop.py`.
- `core/common/form_filler.py`:
  - `resolve_field_answer` now wraps `_resolve_field_answer` with a Yes/No compatibility
    repair (`_yes_no_repair`): a Yes/No question that resolved to a number or a degree
    label ("Do you have 2+ years …?" → `3`, "Do you possess a Bachelor's Degree?" →
    `Bachelors Degree`) now answers Yes/No truthfully from the profile.
  - Deterministic rules: threshold-experience, local-to (No), OPT/CPT (No), security
    clearance (No; Yes when the question is about obtaining one), visa status, tax/permanent
    residence, GitHub link for project questions, criminal-record (No), export-control
    acknowledgement (Yes), salary short phrasings, drug-test willingness, English+other
    language fluency (No), hearing-source questions, essay keywords (coding tools,
    experience, projects).
  - `_ability` tokens extended (`comfortable`, `would this work`, `does that work`,
    `work for you`) so on-site/shift feasibility questions answer No.
- `core/common/answers.py`: the years-of-experience intent key no longer matches
  "Do you have N+ years…" threshold questions.

## [1.0.4] — 2026-12-15

### Indeed SmartApply answers

- `core/platforms/indeed/driver.py`: SmartApply text inputs, `<select>`s and radio groups
  now resolve their answers through the shared `resolve_field_answer` (guards, policy
  rules, profile, answer bank, essay fallback) instead of a bare `lookup()` +
  `_match_profile()`. Radio/select options are picked by the option's own label text via
  `pick_option_text()` (exact, then semantic; a yes/no answer respects the option's
  leading token), replacing the blind `label:has-text("<answer>")` query that missed
  options worded "Yes, I am authorized…".
- `core/common/answers.py`: the sponsorship intent key no longer fires on work
  authorization questions — "Are you legally authorized to work in the United States
  WITHOUT the need for sponsorship…" used to resolve to "Yes" (a false attestation); it
  now falls through to the authorization answer "No".
- Tests: `tests/test_indeed_answers.py`.
- Observed: Indeed went from 0 submitted (22 consecutive authorization skips) to 4
  submitted in the first 3 minutes after the fix.

## [1.0.3] — 2026-12-15

### Profile check on demand + ATS lock recovery

- `scripts/ops/routine.py`: the profile check now runs only for a platform with no
  recorded status (a new platform) or with `--recheck-profiles`. Platforms recorded
  `ready` in `logs/profile_status.json` launch immediately with `--skip-profile-check`
  (no browser profile pass); platforms recorded non-ready (`needs_login`, `unsupported`,
  `unverified`) are reported from the cached status.
- `scripts/ops/supervise.py`: new `--skip-profile-check` passthrough to `run.py`.
- `scripts/run.py`: a stale `.ats_run.lock` whose recorded pid is dead is reclaimed at
  once instead of blocking ATS runs for up to three hours (observed when a runner was
  killed and its supervisor kept exiting in 0 s). Tests: `tests/test_ats_lock.py`.
- Tests: `tests/test_routine.py` covers recorded-status partitioning and recheck.

## [1.0.2] — 2026-12-15

### Fix

- `scripts/ops/routine.py`: `ats` is not a profile platform — passing it to
  `profile_setup.py` made the whole profile check fail and every platform report
  `not ready: unknown`, so a routine tick launched nothing. Platforms without a profile
  concept (`core.profile.adapters.PROFILE_PLATFORMS` misses them) are now marked
  `not_applicable` and launched directly; only real profile platforms are verified. A
  failed `profile_setup` run now reports `error` with the stderr tail instead of silently
  yielding `unknown`.
- Tests: `tests/test_routine.py` adds coverage for the split and the error surfacing.

## [1.0.1] — 2026-12-15

### Daily apply routine

- `scripts/ops/routine.py` — idempotent per-platform top-up launcher: reads today's
  confirmed submissions from `applications.csv`, skips platforms that are done or already
  have a live runner, excludes ambiguous submits, ensures Chrome, verifies/populates each
  platform profile (profile-first gate), then detaches `supervise.py` for the remaining gap
  to the daily target (default 100 per platform). `--status` reports without launching.
- `scripts/ops/routine_tick.sh` — cron entry point (`MK_ROUTINE_TARGET`, default 100).
- Hermes cron job "MK AutoApply daily routine" runs the tick every 2 hours, 07:00–23:00 IST.
- Tests: `tests/test_routine.py` (ledger counting, running-process parsing, action plan).
- Docs: `docs/OPERATIONS.md` § 2a.

## [1.0.0] — 2026-12-15

**MK AutoApply v1.0.0 — Synchronized Product Baseline.** Official synchronized baseline:
2026-12-15, 12:51:02 PM IST (`2026-12-15T12:51:02+05:30`, Asia/Kolkata).

This begins the synchronized release series shared with MK Gmail Handler (both at v1.0.0 on
the same date). The pre-baseline `2.x` history below is preserved, including tags `v2.0.0`,
`v2.1.0`, `v2.1.5` and their GitHub releases. The engine is unchanged in behaviour from
the verified `2.2.2` state; this release standardizes versioning, documentation, CI,
website presentation and repository metadata around it.

### Versioning & release infrastructure

- `VERSION` is the single authoritative version source (`core/version.py`), now `1.0.0`.
  Patch releases increment by exactly `0.0.1` (`docs/RELEASE_PROCESS.md`).
- `scripts/ops/version_sync.py` (`--print` / `--check` / `--sync` / `--bump`) synchronizes
  the README badge, `web/package.json`, website structured data and snapshot version;
  `scripts/run.py` prints the version in its banner and supports `--version`.
- GitHub Actions CI (`.github/workflows/ci.yml`): regression suite + version parity check,
  website build, secrets guard.
- GitHub repository description, homepage, topics and the `v1.0.0` release updated.

### Documentation standardization

- New `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/RELEASE_PROCESS.md`; documentation
  index updated; repo-level `AGENTS.md` and `CLAUDE.md` added for coding agents.
- `docs/QA_REPORT.md` refreshed with the baseline verification record.
- README aligned: version, 96-test suite count, layout, doc links.

### Website

- SEO / discoverability: descriptive title and meta description, keywords, canonical URL,
  Open Graph + Twitter card metadata, `og-image.png`, `robots.txt`, `sitemap.xml`,
  JSON-LD `SoftwareApplication` structured data.
- Showcase shows the current version badge, release history (parsed from this changelog),
  creator credit and repository link.
- Preferred domain `autoapply.mkazi.live` documented as pending: DNS for the subdomain does
  not resolve yet, so the canonical URL stays https://mk-knight23.github.io/mk-autoapply/.

### Verified at baseline

- Regression suite **96/96 pass**; frontend build pass; `version_sync.py --check` OK.
- Snapshot: 2,802 confirmed submissions across 21,595 logged events, 496 answer-bank rules,
  1,369 companies; no private candidate data tracked.

## [2.2.2] — 2026-12-15

### Docs

- **`docs/PRODUCT_BOUNDARIES.md`** — the two-product ecosystem boundary (MK AutoApply =
  Product 01: discover → fill → apply → verify; MK Gmail Handler = Product 02:
  post-application recruitment email) written from this repository's side: what
  AutoApply owns, the fixed nine-platform scope, the shared-data rules (AutoApply owns
  the application ledger; Gmail Handler reads it read-only), independence rules, what to
  do when a request crosses the boundary (document and stop), and AutoApply's success
  metrics.
- README + CONTRIBUTING now state the scope rule and link the boundary document.
- Repo audit for boundary compliance: no Gmail/email/calendar/interview code exists in
  this repository.

## [2.2.1] — 2026-12-15

**Continuous profile upgrade.** The profile-first gate is now a standing loop rather
than a one-time check: every run re-verifies the platform profile and, when the
canonical profile facts changed, pushes an upgrade before applying.

### Added

- `core/profile/payload.py::fingerprint()` — stable sha1 over the canonical facts
  (name, headline, bio, links, location, skills, degree, resume facts).
- `ProfileStatus.fingerprint` is stored in `logs/profile_status.json` on every pass.
- `core/profile/gate.py::ensure_platform_profile` — when the stored fingerprint differs
  from the current payload: with `--send` it runs `populate()` as an upgrade, saves and
  re-verifies; without `--send` it keeps `ready` and notes the pending upgrade. An
  upgrade is never allowed to downgrade a previously verified profile when no Save
  button is found.
- `docs/PROFILE_FIRST.md` — "Continuous upgrade" section documenting the loop.
- New tests: fingerprint change detection, upgrade population on changed facts, dry-run
  pending-upgrade note. 88 → 91 tests.

## [2.2.0] — 2026-12-15

**Profile first.** Applications on a platform now require that platform's candidate
profile to be complete. The engine verifies it, populates missing facts from
`profile.json` + `answers.json`, and refuses to apply on a platform whose profile is not
ready.

### Added

- **`core/profile/` subsystem**
  - `payload.py` — canonical profile payload (name, headline, bio, location, links,
    skills, degree, resume, remote/relocate facts) built from `profile.json` +
    `answers.json`.
  - `adapters.py` — profile adapters per platform with `verify()` and `populate()`:
    - **Wellfound** (`/profile/edit`): reads name, bio, website, LinkedIn, GitHub,
      what-I've-built and the react-select values (location, primary role, years);
      fills empty text fields; flags react-selects for manual pick; clicks Save.
    - **ZipRecruiter** (`/profile` + `/profile/edit/about-me`): about-me fields
      (first/last name, phone, headline, residence location), profile sections
      (about me, executive summary, work experience, education, skills), remote/relocate
      radios; fills empty fields, answers unchecked radios, clicks Save.
    - **Indeed** (`profile.indeed.com`): session, resume presence, name visibility;
      uploads the resume when missing.
    - **MyGreenhouse**: session/captcha check, delegates to the 9-section
      `setup_profile`.
    - **Glassdoor / SimplyHired** alias to Indeed; **Dice / LinkedIn / BuiltIn**
      session-checked generics; **ATS / HiringCafe** `not_applicable`.
  - `gate.py` — `ensure_platform_profile(...)` verifies, populates only when `--send`,
    treats an unsaved fill as `incomplete`, records `logs/profile_status.json`, never
    crashes a run (`error` status instead).
- **`scripts/ops/profile_setup.py`** — verify/populate CLI (`--platform all|<list>`,
  `--send`, `--verify-only`, `--json`).
- **`run.py` profile-first gate** — every selected platform is gated before dispatch;
  platforms that are incomplete/needs_login/unsupported are skipped with a clear
  `[profile-gate]` line. New flags `--profile-only` and `--skip-profile-check`
  (propagated to multi-platform child processes).
- **`docs/PROFILE_FIRST.md`** — design, adapter matrix, CLI, gate behaviour, how to add
  an adapter. `docs/OPERATIONS.md` quickstart updated.
- New `tests/test_profile_gate.py` (13 tests): payload building, adapter registry and
  aliases, ready/incomplete/dry-run/needs-login/error gate paths, status persistence,
  CLI flag parsing. 75 → 88 tests.

### Verified live (2026-12-15)

`profile_setup.py --verify-only` against the logged-in Chrome profile:
**wellfound, ziprecruiter, indeed, mygreenhouse → ready**; dice, linkedin →
`needs_login`; builtin → `unsupported` (profile URL not yet confirmed).

## [2.1.7] — 2026-12-15

Research-driven upgrades after surveying open-source auto-apply projects (AIHawk,
OfferOS, Morrow, Little AI Helper, JobSpy). No scope expansion: still the same nine
platforms, no scoring, no CAPTCHA bypass, no proxies.

### Added

- **`core/common/guards.py` — protected-question guard layer** (from OfferOS
  `packages/autofill/src/guards.ts`). Self-identification, work authorization /
  sponsorship, salary, consent, legal declarations and export-control questions are
  classified deterministically and may only be answered from an explicit answer-bank key
  or a deliberate policy rule — never a fuzzy bank match and never generated prose.
  `form_filler.resolve_field_answer` routes protected questions through the guard.
- **`core/common/eligibility.py` — posting-level eligibility scan** (from Little AI
  Helper's eligibility badge). Reads the posting text the driver already fetched and
  classifies it as `no_sponsorship`, `citizenship_or_clearance_required`,
  `sponsorship_offered` or `unknown`, with the matching snippet as evidence. Logged to
  `logs/eligibility_scan.jsonl`; ATS drivers skip only when `MK_ELIGIBILITY_SKIP=1`.
- **`core/common/evidence.py` — submission evidence** (from AIHawk's "what each page
  said, with a screenshot"). Every confirmed Greenhouse / Lever / Ashby / Workable
  submission saves a screenshot to `logs/evidence/` plus an `index.jsonl` row. Disable
  with `MK_EVIDENCE=0`.
- **`scripts/ops/answer_gaps.py` — answer-gap inbox** (from OfferOS answer-gaps and
  Morrow's Action inbox). Aggregates `required_field_empty:` /
  `unanswered_required_question:` labels from the ledger and blank entries from
  `logs/unknown_questions.json`, ranks them by frequency and flags whether the answer
  bank can already answer each. Writes `logs/answer_gaps.md`; `--json` for machine use.
  First run: 2,137 distinct blocking questions, 1,253 still open, 884 answerable from
  the bank — the answerable ones point at driver paths that bypass the shared resolver.
- **`docs/ATS_SPECS.md`** (from AIHawk `src/aihawk/plugins/*.md`): one capability sheet
  per ATS driver — discovery feed, URL shapes, form quirks, confirmation, evidence.
- Fixed a misleading intent mapping in `answers.py`: the generic "do you currently
  reside in …" pattern no longer maps every residence question to the Poland key's "No".

### Tests

- New `tests/test_guards_eligibility.py` covering guard classification, no-fuzzy guard
  lookup, no-prose-for-protected, eligibility verdicts + env gate, evidence screenshot +
  index, and the answer-gap ranking. 67 → 75 tests.

## [2.1.6] — 2026-12-15

Form-fill reliability pass driven by the 10:00–11:30 ATS failure log.

### Showcase & repository

- **Gold + sky-blue theme** across the whole showcase (amber gold primary accents/CTAs, sky-blue
  secondary data and charts, deep-navy canvas with gold/sky grid backdrop, gold focus ring).
  Charts recoloured to gold bars, sky-blue platform share; README screenshots regenerated.
- `web/src/data/snapshot.json` refreshed: **2,802 submitted · 21,595 logged events · 496 rules ·
  67 tests · 1,369 companies**, deployed to https://mk-knight23.github.io/mk-autoapply/.
- Docs realigned with the 2026-12-15 ledger: README reference numbers and lessons,
  `docs/PLATFORM_STATUS.md` scoreboard/reasons, `docs/GLOBAL_PORTALS.md`, `docs/QA_REPORT.md`
  current-verification section, version 2.1.6.

### Fixed

- **Embedded Greenhouse react-select questions left blank** — pointer clicks inside tall
  `#grnhse_iframe` forms time out on Playwright's stability check and synthetic mouse
  events never reach react-select. The combobox filler now falls back to the keyboard
  path (focus → `ArrowDown` → option → `Enter`, or type-to-filter then `Enter`) and
  verifies the selection actually landed before counting the field filled.
- **30s stalls on stale option lists** — `_menu_options` no longer falls back to a
  page-wide `[role="option"]:visible` query (which matched the phone country picker);
  options are read in one JS round-trip instead of per-option `inner_text()`.
- **Chrome autofill concatenation** — focusing `#first_name`/`#last_name` on Greenhouse
  boards prefilled `KAZI`, so `fill("Kazi")` produced `KAZIKazi` and the submit failed
  validation. `safe_fill_text` clears after focus, fills, reads the value back and
  retries with keystrokes.
- **Slow iframes filled nothing** — Greenhouse driver waits for form controls to exist
  inside the resolved root (page or embed) before filling; `"First Name*"` validation
  failures on custom careers sites (Pinterest) came from this race.
- **Wasted submits on forms with a known-blank required control** — a pre-submit check
  returns `skipped: required_field_empty: <label>` instead of clicking submit and
  logging a server validation failure.
- **False residence answers** — "What U.S State do you currently reside in?" fuzzy-matched
  the bank's `"Do you reside in Poland?" -> No` and the picker then clicked the first
  state (`Illinois`). U.S.-state / Canadian-province pickers now resolve to
  `Outside US (India)` and the arbitrary first-option pick for state/country lists is
  gone; the explicit `"I am not located in the United States"` option resolves correctly.
- **Screening rules** — `Degree*` → `Bachelors Degree` (was unresolved: 17 Meridial
  failures), `Discipline*`, `End date year*`, `What is your preferred name?*`, and
  labels carrying `(required)` / `(optional)` suffixes (`Location * (required)`).
- **Cover-letter placeholders** — `generate()` now reads `profile.json`; essays no
  longer contain `"Hi your team team — I'm your name ... Portfolio: your portfolio URL"`.
- **Browser-closed failure storm** — when the shared Chrome disappears mid-run the ATS
  runner stops instead of logging one failure per remaining vacancy (76 bogus failures
  on 2026-12-15 when Chrome was restarted), leaving them pending for the next run.
- **Retry of definite non-submissions** — `validation` / `no_submit_button` outcomes are
  retried up to twice after a filler fix (ambiguous outcomes — captcha, unknown result,
  no confirmation — are still never retried).

### Tests

- ATS runner stops on a closed browser without logging failures.
- Degree/residence screening rules, profile-grounded cover letters, `_menu_options`
  listbox scoping. 60 → 64 tests.
- `test_run_ats_dry_run_and_skip` no longer depends on the live `.ats_run.lock`.

### Ashby

- `first_empty_required()` (shared with Greenhouse) now runs before submit; Ashby's
  generic "Your form needs corrections" is replaced by
  `skipped: required_field_empty: <question>` so the exact blank screening question is
  recorded (e.g. Notion: "What are some AI specific technologies you are comfortable with?").

### Truthful eligibility rules

- Resolves (all from profile facts, never guessed): `GPA` → profile `cgpa`,
  "preferred location" → profile city, "Are you currently an employee at X?" → No,
  "previously worked at / consulted for X" → No, "need a visa / work permit" → Yes,
  privacy-acknowledgement consent → Yes, U.S.-state phrasing variants
  ("Please select the state in which you currently reside") → `Outside US (India)`,
  and on-site/hybrid availability questions (office hub days, 3x/week in-office,
  "are you able to work onsite") → No. Guarded so "Do you have office experience?" and
  remote-work questions are untouched. `essay_fallback` also covers "summarise/summarize".
- `required_field_empty` skips are retried at most once and only while the named
  question is answerable from the bank/rules.
- Cover-letter template no longer emits "Hello your team team".

### Expired postings

- `is_expired_posting()` (shared by Greenhouse, Lever, Ashby, Workable) detects closed
  postings ("no longer open", "might have closed", "Job not found", 404) and returns
  `skipped: expired_posting` instead of `no_submit_button`. Verified against live dead
  links (Verkada Greenhouse, Spotify Lever 404, Cohere Ashby) and no false positive on a
  live Greenhouse posting.
- `run_ats` excludes `expired_posting` permanently, and only retries a
  `required_field_empty` skip when the named question is now answerable from the answer
  bank or screening rules — no more re-burning every run on a permanently blank question.

### ZipRecruiter diagnostics

- `_fill_container_questions` appends a `zr_question_unanswered` line to
  `logs/zr_modal_dump.json` (aria label, resolved answer, option counts, popover /
  candidate DOM) when a combobox question cannot be committed, instead of failing
  silently. 66 tests.

## [2.1.5] — 2026-12-15

Sync of production fixes into the public tree.

### Fixed

- **`grnh.se` classified as `other`** — Greenhouse short links were never attempted. Now routed
  to the Greenhouse driver; 190 fresh links became drivable (fresh drivable 62 → 252).
- **Glassdoor Cloudflare detection** (`portal_handoff._is_challenge`) — per-listing "Just a
  moment…" / "Humans only" challenge is now reported as `blocked_captcha` instead of burning
  the listing; never solved or bypassed.
- **Lever `createdAt` epoch ms** normalised to ISO-8601 UTC in the board scraper.

### Added

- `scripts/ops/indeed_countries.sh` in the public tree (production path generalised to a
  relative root).
- Tests for `grnh.se` / secondary-host classification (60 total).

### Data

- Showcase snapshot refreshed: 2,761 submitted / 21,215 logged events / 496 rules.

## [2.1.4] — 2026-12-15

The 13-ATS employer article, reversed for the applicant.

### Added

- **`docs/ATS_APPLICANT_GUIDE.md`** — all 13 ATS (Ashby, BambooHR, Breezy, Comeet, GoHire,
  Greenhouse, JazzHR, Jobvite, Lever, Recruitee, Recruiterbox, SmartRecruiters, Workable)
  from the applicant's side: verified public feed, backlog count, keep/add/defer/drop verdict.
- **Secondary ATS clients** (`core/platforms/ats_secondary/client.py`): Breezy `/{host}/json`,
  SmartRecruiters `api.smartrecruiters.com/v1/companies/{company}/postings`, BambooHR
  `/{host}/careers/list`.
- **`scripts/scrape/scrape_ats_secondary.py`** — seeds from companies already in our queue.
  First run: 27 boards, fetched 784, role-matched 108, queued 108.
- `classify_ats` recognises breezy.hr, smartrecruiters.com, bamboohr.com.
- 4 parser tests (58 total).

### Verdicts

- Keep: Greenhouse, Ashby, Lever, Workable (feeds + drivers); Breezy, SmartRecruiters,
  BambooHR, Teamtailor, HiringCafe (feeds).
- Defer: Recruitee (feed works, 1 link).
- Drop: JazzHR (HTML only), GoHire, Recruiterbox, Jobvite, Comeet (≤2 links each).

## [2.1.3] — 2026-12-15

ATS platform study and Teamtailor discovery.

### Added

- **`docs/ATS_PLATFORMS.md`** — Greenhouse, Lever, Ashby, Teamtailor and Hirex side by side:
  discovery endpoints, apply URL shapes, recency fields, what is common (public read-only JSON
  feed + private HTML form, no public submit API), and current status in the engine.
- **Teamtailor discovery** (`core/platforms/teamtailor/client.py`): each career site's public
  `/jobs.json` JSON Feed 1.1, numeric `_jobposting.identifier.value` as id, `next_url`
  pagination, `date_published` recency. `scripts/scrape/scrape_teamtailor.py` queues
  role-matched jobs into the ATS queue with `posted_at`.
- `classify_ats` recognises `teamtailor.com`.
- 3 parser tests (54 total).

### Fixed

- **ZipRecruiter modal answers**: country-named work-authorization questions ("authorized to
  work in the United States?"), sponsorship, and government-employee questions are now answered
  from the profile's own country of record (truthful: no for US while based in India, yes for
  India).

### Researched, not built

- **Hirex** (gethirex.com): career boards at `app.gethirex.com/o/{org}/` are client-rendered;
  no public feed, no API route in the JS bundle, zero backlog — deferred.

## [2.1.2] — 2026-12-15

Nine-platform audit and the HiringCafe integration.

### Added

- **HiringCafe discovery via its official MCP endpoint** (`core/platforms/hiringcafe/client.py`).
  `search_jobs` / `get_job_details` over JSON-RPC at `https://hiringcafe.com/api/mcp`, markdown
  parser, `discover_hiringcafe.py` CLI and `run.py --platform hiringcafe`.
  Measured: plain urllib → 403, `curl_cffi chrome124` → 200; job pages are Cloudflare-gated, so
  HiringCafe is DISCOVERY_ONLY. First funnel: fetched 230 → unique 134 → role-matched 65 → queued.
- **Cross-source dedupe** in HiringCafe discovery: a vacancy already submitted elsewhere is
  dropped by normalised company + title (2 dropped on the first run).
- 3 parser tests (51 total).

### Investigated, not built

- **Google Jobs** — no public search API; pages heavily protected; same ToS question as Indeed.
  Employer boards and HiringCafe already mirror the same vacancies.

# Changelog

All notable changes to this project. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/).

## [2.1.1] — 2026-12-15

Simple-mode upgrades from the campaign brief. No architecture change, no scoring.

### Added

- **Target-role keyword filter** (`core/common/target_roles.py`, `config.yaml: target_roles`).
  Twelve roles by default; a title is in or out — no percentage. Matches a role phrase, a
  known synonym, or an unambiguous AI token; word boundaries keep "Email Marketing" and
  "HTML" out. Wired into Indeed discovery and Glassdoor/SimplyHired discovery;
  `discover_indeed.py --all-roles` bypasses it.
- **PAUSE sentinel** — `touch PAUSE` holds every driver at its next job boundary (checked in
  `Throttle.wait`) and holds supervisors at the attempt boundary; `rm PAUSE` resumes the same
  session. Complements `STOP`.
- **Batch date capture** — the ATS board scraper now records `posted_at` (Greenhouse
  `first_published`/`updated_at`, Lever `createdAt`, Ashby `publishedAt`), so "last 3 days"
  is enforceable; 799 existing rows were backfilled.

### Fixed

- `portal_handoff` detects a Glassdoor/Indeed anti-bot interstitial before clicking Apply and
  returns `blocked_captcha` instead of driving into it.

## [2.1.0] — 2026-12-14

The Indeed wizard works, and the claims that it couldn't were wrong.

### Fixed

- **Indeed Apply submits end to end.** Three bugs, not a reCAPTCHA gate: the apply module
  pre-fills the phone and React inputs *append* on repeated `fill()` while the filler skipped
  fields that already had a value; the dial-code selector defaulted to the job's country while
  the candidate's number was `+91`/`+1`; and the wizard opens its own tab, so real submissions
  were logged as `modal_incomplete_after_submit`. Measured after the fix: **6 of 7 submitted in
  ~100 seconds**. The previous "reCAPTCHA-gated" conclusion stood for weeks and cost every
  application these portals could have produced.
- **Confirmation is read across every open tab**, not only the one being driven.
- **Resume page navigation is not a question.** `_r_8_-page` ("Page 1"/"Page 2") was answered as
  a required field, skipping 22 New Zealand applications.
- **The Continue button is chosen by visibility and enabled state**, not `.first` among hidden
  responsive duplicates — a hidden copy made every step look unadvanceable.
- **Rate limiting is classified.** A 429 serves the wizard shell with no fields; it now reports
  `blocked / rate_limited` and stops the batch instead of consuming the queue.
- **`already_applied` is detected** with a short poll, checked after the success check.
- **Submit falls back to a direct DOM click** when the pointer is intercepted
  (`submit_click_intercepted`).
- **Tabs no longer leak.** 24 open submitted tabs previously wedged `connect_over_cdp` at 30 s
  while `/json/version` still answered 200.

### Added

- **`core/platforms/portal_handoff.py`** — Glassdoor and SimplyHired delegate into the Indeed
  engine instead of reimplementing it. Measured: 24 of 25 Glassdoor GB listings submitted.
- **Glassdoor across ten markets** (GB, US, CA, AU, IE, DE, IN, SG, NZ, FR) and SimplyHired
  across three. One discovery sweep produced 235 new listings.
- **Country-aware work authorization** — answered truthfully from the profile's own country:
  yes within it, otherwise the job is skipped as ineligible rather than self-disqualified.
- **`--never-skip` free text** — a declined-answer `N/A`, logged to `logs/declined_answers.log`,
  never applied to yes/no, clearance, salary or self-identification.
- **`scripts/tools/portal_batch.py`** — apply through portal queues with dedupe and ledger rows.
- **Docs rewritten where they were wrong**, not merely refreshed: `INDEED_PLAYBOOK.md` and
  `GLOBAL_PORTALS.md` now carry the measured result instead of the gate theory.

### Removed

- Seven superseded probes (`portal_assist`, `indeed_assist`, `inspect_smartapply`,
  `smartapply_walk`, `portal_probe`, `apply_destination_probe`, `indeed_single_test`), leaving
  six focused tools.

## [2.0.0] — 2026-12-11

First open-source release. Renamed and restructured from the private V2 engine; no personal
data ships in the repository.

### Added

- **Discovery:** Indeed GraphQL client (`core/platforms/indeed/api.py`) returning structured
  jobs with real posting dates and employer URLs across six markets.
- **Discovery:** SimplyHired parser reading the server-rendered `__NEXT_DATA__` payload —
  no browser required — with an `indeed`/`ext` routing flag.
- **Discovery:** `scripts/scrape/scrape_ats_boards.py` for Greenhouse, Lever and Ashby public
  boards, with an expandable company slug list.
- **Showcase website** (`web/`): React + Vite dashboard with a "Today" session report,
  platform matrix, ledger browser and a live telemetry API.
- **`goto_with_retry`** helper with exponential backoff.
- **Overlay dismissal** matching consent buttons by label, not vendor ids.
- **Phone sanitiser** reducing any value to a single dialable number.
- **Answer-bank intent families** for authorisation, sponsorship, consent and standard fields.
- **Docs:** `docs/PLATFORM_STATUS.md` with per-platform failure histograms.

### Changed

- All hard-coded candidate values removed from source; everything reads `profile.json`.
- `VALID_STATUSES` accepts `blocked` and `awaiting_submit` (previously raised, silently
  dropping rows).
- Cover-letter templates are profile-driven with neutral defaults.
- Repository restructured into `core/`, `scripts/`, `web/`, `tests/`, `docs/`, `extension/`.

### Fixed

- ZipRecruiter conversion: question text normalisation, multi-candidate lookup and searchable
  select fallback.
- ATS deadlock when two supervisors run: the stale child held `.ats_run.lock` and every new
  attempt exited with zero work.
- 559 `Page.goto` failures caused by single-attempt navigation.
- Duplicate-suppression blind spot where terminal-failure reasons were not excluded.

### Known issues

- Lever, Ashby and Workable submit but cannot always be confirmed; such rows are recorded as
  ambiguous and excluded from retries.
- Wellfound enforces 275 active applications per account.
- Indeed submission is assisted-only by design.

## [1.x] — private

Internal iterations: ZipRecruiter, MyGreenhouse, Wellfound and direct-ATS drivers, the atomic
run lock, supervised runner and the append-only ledger. Not publicly released.
