# Live Campaign & Runtime Rollout Results (`v1.0.78`)

- **Deployment Sync**: Synced `core/`, `scripts/`, `tests/`, `VERSION`, `CHANGELOG.md`, and `requirements.txt` from `/Users/mkazi/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core` into `/Users/mkazi/.mk-autoapply-live/` (`diff -rq` confirmed zero code drift).
- **Active Candidate**: `MK-0001` (`MK_CAMPAIGN_ALLOWLIST=MK-0001`, `MK_JOB_LEVEL_DEDUP=1`). `MK-0002` remains safely halted on its `STOP` (`Launch hold`) file with zero cross-contamination.
- **Live Processes Verified (`v1.0.78`)**:
  - `core.orchestration.supervisor` (`pid=31477`) managing parallel lanes:
    - `ats-greenhouse` (`pid=31483`)
    - `ats-ashby` (`pid=31484`)
    - `ats-lever` (`pid=31485`)
    - `mygreenhouse` (`pid=31486`)
    - `wellfound` (`pid=31487`)
    - `reconciliation` (`pid=31482`, completed clean `rc=0`)
- **Browser Health**: Chrome CDP `127.0.0.1:9222` active with **`4` open page tabs**; tab watchdog actively pruning stale blank tabs (`tab-1a2cf6b3cd9-9885-55935`).
- **Cumulative Same-Day Confirmed Submissions (`2027-01-01` Ledger Snapshot)**:
  - `total=1626` processed rows today, **`submitted=193`** verified submissions (`ats: 184`, `simplyhired: 3`, `naukrigulf: 2`, `hiringcafe: 2`, `mygreenhouse: 2`).
