# Multi-Candidate Isolation Validation (`MK-0001` & `MK-0002` Pilot)

**Candidate Expansion**: FROZEN (`MK-0001` and `MK-0002` only; `MK-0003`..`MK-0005` untouched).

## 1. Runtime & Env Isolation Hardening (`v1.0.78`)

- `scripts/run.py` now exports candidate-scoped environment directories immediately upon resolving `CandidateContext`:
  - `MK_CANDIDATE_ID`
  - `MK_CANDIDATE_STOP_FILE`
  - `MK_EVIDENCE_DIR`
  - `MK_LOG_DIR`
  - `MK_VERIFICATION_DIR`
  - `MK_FORMS_AUDIT_DIR`
  - `MK_TAB_STATE_ROOT`
  - `MK_LIMITS_STATE`
  - `MK_VERIFICATION_SKIP_PATH`
- `scripts/run.py` passes `path=str(Path(ctx.workspace_dir) / "logs" / "platform_limits.json")` into `rate_limits.gate_and_report()`, eliminating shared global `logs/platform_limits.json` cross-talk.

## 2. Live Verification Checks (`2027-01-01`)

| Check | `MK-0001` | `MK-0002` |
|---|---|---|
| Workspace Root | `/Users/mkazi/.mk-autoapply-live` | `/Users/mkazi/mk-autoapply-data/candidates/MK-0002` |
| Ledger CSV | `/Users/mkazi/.mk-autoapply-live/applications.csv` | `/Users/mkazi/mk-autoapply-data/candidates/MK-0002/applications.csv` (`479` historical rows) |
| Chrome CDP Port | `127.0.0.1:9222` (`UP`, `4` page tabs) | `127.0.0.1:9223` (`DOWN`, isolated non-owner port) |
| Pre-Dispatch / Identity Gate | Live (`MK_CAMPAIGN_ALLOWLIST=MK-0001`) | `STOP` hold active (`Launch hold`); `identity_blockers=[]`, `readiness_blockers=[]` |
| Non-Submitting CLI Check | Active under `v1.0.78` supervisor (`pid=31477`) | `profile_setup.py --verify-only` & `scripts/run.py --candidate MK-0002 --platform ats` both exited cleanly with `STOP/PAUSE active for candidate MK-0002 — halting.` |
