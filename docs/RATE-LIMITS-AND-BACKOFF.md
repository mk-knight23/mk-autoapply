# Rate limits, caps and long-run failure analysis (2026-12-28)

## What the ledger says (applications.csv, 85,769 rows since 2026-11)

| status | rows | share |
|---|---:|---:|
| skipped | 75,698 | 88.3% |
| failed | 5,289 | 6.2% |
| submitted | 3,433 | 4.0% |
| dry_run | 1,280 | 1.5% |
| submission_unknown | 53 | — |
| needs_review | 11 | — |
| blocked | 5 | — |

Top failure clusters (failed rows, all dates):

| count | cluster |
|---:|---|
| 1,143 | **wellfound**: `GraphQL errors during CreateJobApplication: Sorry, you've reached the maximum number of active applications.` (+46 skipped) — account cap (~272 active apps) re-tried as a failure loop |
| 1,112 (+72, +64, +18 ...) | `Target page, context or browser has been closed` — Chrome crash / tab watchdog / DNS outage windows |
| 347 | `form_not_ready` |
| 188 (+146 dry-run) | `captcha` (ats, simplyhired) |
| 143 | `Whoops! The job listing you are looking for is no longer publicly available` |
| 112 | `ashby_no_confirmation` |
| 97 · 86 · 66 · 48 · 22 · 22 · 18 · 15 · 14 | Greenhouse/Ashby/Lever **validation**: `School*`, `Your form needs corrections`, `Are you open to working in-person in one of our offices 25% of the time?*`, `Are you legally authorized to work…*`, `How did you hear about this job?*`, `Degree*`, `Applicant Privacy Acknowledgement *`, etc. |
| 49 | wellfound `GraphQL HTTP 403` security check |
| 19 + 9 + 5 | ziprecruiter `challenge` / `too many requests` / `rate limit` |
| 14 | ats `429` |

Rate-limit-like hits across statuses: **1,636** rows. Before this change, only Indeed had a
cooldown (`scripts/run.py::_run_in` → `logs/indeed_cooldown.txt`, 10 min). Everything else
kept submitting to a platform after a 429 / cap / challenge page.

Daily submissions (Dec): 522 (Dec 11) → 67/21/23 (12-14) → 140/113/86/115 (15-18) → 141
(21) → 36/56 (23-24) → 2/15/3 (26-28). The long-run equation:

> submissions/day = (eligible fresh jobs − saturation) × (1 − per-job skip rate) × **platform
> availability** − outage loss.

The 88% skip share is saturation (`company_already_applied` 21,344 ziprecruiter + 5,018
naukrigulf + 2,347 simplyhired + 1,884 ats + ...). The remaining lever is **not burning the
platforms**: every 429/cap/challenge error costs future eligibility of the whole platform
(window hours to a day), so a cooldown is cheaper than hammering.

## Design (see core/common/rate_limits.py)

Follows the `api-rate-limit-handler` skill: classify → respect upstream hints → capped
exponential backoff with jitter → proactive limiter → circuit breaker.

* **Kinds & rules**
  * `account_cap`: "maximum number of active applications", "active app cap/limit",
    "account cap" → base 6 h, cap 24 h.
  * `rate_limited`: "too many requests", "rate limit(ed)", "You have been rate limited",
    "HTTP 429", "429 too many", "slow down", "try again later", "quota exceeded"
    → base 10 min, cap 6 h.
  * `security_challenge`: "security check", "verify you are human", "unusual activity",
    "challenge required", "cloudflare", "just a moment" → base 30 min, cap 4 h.
  * `captcha`: needs 3 hits inside 15 min before starting a cooldown (a single captcha job is
    not a platform block) → base 10 min, cap 2 h.
* **State**: `logs/platform_limits.json` (`MK_LIMITS_STATE` to override), atomic replace;
  entry per platform `{kind, attempts, until, updated_at, events, last_reason}`.
* **Escalation**: `until = now + min(cap, base * 2^(attempts-1))`; attempt counter decays after
  12 h without a limit event. Events inside 60 s of an **active** cooldown are burst-suppressed
  (counted once) so an outage reported by 100 queued jobs does not jump the backoff to max.
* **Hooks**
  * `core/common/logger.py::log_application` → `rate_limits.observe_result(platform, status,
    reason)` after every ledger write. A `submitted` result clears the platform's cooldown
    (successful traffic = recovery). Observability layer: wrapped in try/except.
  * `scripts/run.py::main` → `rate_limits.gate_and_report(selected)` before opening any
    browser; a cooled platform is skipped with a `[cooldown] …` line and the worker exits
    quickly (supervisor recycle stays in cadence — no browser work).
  * Operator CLI: `python -m core.common.rate_limits status` / `clear <platform>`.
  * `rate_limits.backoff_delay(attempt, base, cap, jitter)` for retry loops.
* **Tests**: `tests/test_rate_limits.py` (16 tests: classification, escalation/cap, burst
  suppression, expiry, recovery, captcha threshold, filter/gate, env path, logger hook).

## Remaining gaps (next passes)

1. **Browser crash resilience**: 1,112 "Target page… closed" failures. `page_recovery.py`
   exists; wire the per-item retry (fresh tab once) before failing an item, and surface a
   "browser unhealthy" health event so supervisor restarts Chrome instead of re-failing jobs.
2. **Validation-answer coverage**: `School*`, `Degree*`, `How did you hear about this job?*`,
   `Are you open to working in-person…?*`, `Are you legally authorized to work in the country
   you are applying to?*` — add deterministic rules (some already added for Reasonable
   Adjustments, referral, diploma, ever-worked-for).
3. **Wellfound driver**: map the "maximum number of active applications" GraphQL error to
   `status=blocked, reason=account_cap` at the source instead of generic `failed` (the new
   cooldown still triggers via the reason text).
4. **Greenhouse email verification** (10 rows) — needs email-code fetch from Gmail inbox.
5. **Per-host token bucket** for discovery scraping (httpx provider currently 5 s cooldown on
   429/503 only).
6. **`python -m unittest discover -s tests` env note**: two legacy tests depend on ambient
   state (tab registry in `logs/browser/tabs.json`; `scrapling` provider present) — run with
   `MK_TAB_STATE_ROOT=$(mktemp -d)` and note the scrapling provider expectation.
