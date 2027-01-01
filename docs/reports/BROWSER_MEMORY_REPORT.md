# Browser & Memory Efficiency Report

- **Target Host**: Apple Silicon (`darwin`), `16 GB` RAM, Chrome CDP primary (`127.0.0.1:9222` for `MK-0001`).
- **Observed Baseline (`2027-01-01T09:24`) under `v1.0.77`**:
  - Chrome `9222` open page tabs: `9` (steady under `TabManager.enforce_cdp_tab_cap()` threshold `14`, tightening to `10` at `>= 5.5 GB` Chrome RSS).
  - Chrome process-tree aggregate RSS measured at baseline: `7926.2 MB` across `9` open page tabs (`36` active autoapply worker/helper processes).
- **Browserless Discovery vs Browser Fallback (`v1.0.78`)**:
  - ATS JSON feeds (`boards-api.greenhouse.io`, `api.lever.co`, `api.ashbyhq.com`), `ats_secondary` (`SmartRecruiters`, `Breezy`, `BambooHR`), `Remotive`/`Himalayas`/`Arbeitnow`, and `ScraplingProvider` HTML/JSON-LD extraction execute with **0 Chrome launches**.
  - Conditional `ETag`/`304` + TTL HTTP caching avoids redundant downloads and cuts browserless `fetch_json_feed` p50 latency from `6.33 ms` to `1.69 ms`.
  - Pre-filtering `seen_urls` before `resolve_ats_destination()` eliminates wasted HTTP hops on remote board refreshes.
  - When unauthenticated JS hydration is required (`adaptive_routing`), `DiscoveryManager` uses standalone `lightpanda` (`1.0.10`, benchmarked at `30.17 MB` idle, `42.84 MB` peak, `0.133s` launch, `orphan=False`), leaving authenticated Chrome `9222` exclusively for live form submissions and HITL workflows.
  - Post-submit `submission_pending` tab locks in Ashby and MyGreenhouse are now released via `finalize_submission_outcome()` on every exit path, preventing stale protected tabs from accumulating in `tabs.json`.
