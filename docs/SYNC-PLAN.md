# Production Synchronization Plan (dev → live runtime)

Generated: 2026-12-28T14:39:20+0530  
Dev: `~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core`  
Live: `~/.mk-autoapply-live`

This is a **review artifact only** — nothing was copied. The live campaign is STOPPED;
applying this plan requires an explicit owner decision and a fresh STOP handoff.

## Files that would be added to the live runtime

- none

## Files that would be modified

- `docs/SYNC-PLAN.md`

## Protected live-runtime paths (never overwritten)

- `CAMPAIGN.md`
- `STATUS.md`
- `STOP`
- `VERSION`
- `account-holds.json`
- `answers.json`
- `applications.csv`
- `campaign_parallel.yaml`
- `config.yaml`
- `profile.json`
- `queue_state.json`
- `resume.pdf`

## Files present only in the live runtime (preserved as-is)

- none

## Suggested reviewed apply (manual, after approval)

```bash
rsync -avn --exclude '__pycache__' --exclude '*.pyc' ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/core/ ~/.mk-autoapply-live/core/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/scripts/ ~/.mk-autoapply-live/scripts/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/tests/ ~/.mk-autoapply-live/tests/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/web/src/ ~/.mk-autoapply-live/web/src/
rsync -avn ~/Documents/ChatGPT/MK-AUTOApply/mk-autoapply-core/docs/ ~/.mk-autoapply-live/docs/
# (dry-run with -n first; drop -n only after reviewing this plan)
```

Never sync: `answers.json`, `profile.json`, `applications.csv`, `logs/`, `queue/`,
`user_data/`, `campaign*.yaml`, `STOP`/`PAUSE`, `state/`, `backups/`, `.venv`.

## Verification after a future apply

1. live `VERSION` matches the reviewed version;
2. `logs/orchestrator/state.json` STOP state unchanged; 3. `.venv/bin/python -m unittest
tests.test_tab_lifecycle_p0 tests.test_browser_operating_modes` inside the live root;
4. `scripts/ops/browser_modes.py --root . show` reports the same mode as before.
