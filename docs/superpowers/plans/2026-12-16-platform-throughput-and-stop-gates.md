# Platform throughput and stop gates

## Goal

Make the daily runner accurately target up to 100 confirmed submissions on each independent, supported application engine, while reporting why any platform cannot reach its target. Keep account gates, explicit user facts, one-application-per-company deduplication, and ambiguous-submit protections intact.

## Findings

- `scripts/run.py --platform all` and `scripts/ops/routine.py` maintain different platform lists; routine includes legacy adapters and misses supported portal paths.
- Routine status currently says `would launch` without showing the profile or challenge gate that a real launch will encounter.
- The supervisor retries after a successful exit code even if the run log says it halted for CAPTCHA or another manual gate. The scheduled routine can then relaunch it.
- Glassdoor and SimplyHired share the Indeed submission engine; they cannot honestly be counted as independent engines. HiringCafe is discovery/routing only. Direct ATS means employer-hosted boards and each confirmed submission is counted under `ats`.
- The daily ledger contains high counts of required-answer skips and company duplicates; confirmed submissions remain much lower than attempted listings.

## Proposed implementation

1. Define one canonical registry for submission engines, aliases/handoffs, discovery-only sources, and legacy adapters. Use it for `run.py --platform all`, routine defaults, running-process parsing, CLI help, and status output. Count Indeed handoffs under the Indeed engine and direct employer-board submissions under ATS.
2. Change routine status to report current profile readiness and persisted manual-block state per target, matching the checks a real launch will use. Do not describe a blocked platform as launchable.
3. Make supervisor and scheduled routine honor explicit halt markers from a run (CAPTCHA, login/verification, active-application cap, or other manual intervention). Keep the worker stopped until a fresh manual readiness check clears the condition. Do not retry unknown submission outcomes.
4. Improve per-platform completion reporting to separate confirmed count, remaining target, eligible queue exhaustion, required-answer gaps, duplicate-company skips, profile/login gates, and challenge/cap stops. Reuse only answer facts already confirmed by the user; do not infer missing application facts.
5. Refresh discovery only through configured public sources and existing supported board APIs. Preserve application caps, dedupe, manual verification gates, and platform terms; do not add CAPTCHA bypasses or attempt limits designed to force submissions.

## Files expected to change

- `scripts/run.py`
- `scripts/ops/routine.py`
- `scripts/ops/supervise.py`
- Shared platform registry module under `core/` (exact location chosen after inspecting import structure)
- Focused documentation describing counts, aliases, and block recovery

## Verification and review

- Follow the repository's required red/green workflow for the changed orchestration behavior, then run the focused suite and broader project checks.
- Inspect a status-only routine report and a controlled supervisor run to confirm blocked platforms are not relaunched and healthy platforms retain their existing target behavior.
- Review the diff for platform accounting, duplicate-company behavior, PII/secrets, and ambiguous submission handling before shipping.

## Limits

The system can target 100 per independent engine, but it cannot guarantee 100 confirmed submissions on every engine. Results depend on eligible open jobs, user-approved answer facts, account readiness, employer/platform limits, and manual challenges. A platform without an independent submit engine is reported as a discovery/handoff source, not given a misleading separate quota.
