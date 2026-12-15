# Documentation index

Start with the runbook, then read the playbook for whichever platform you are touching.

| File | Read it when |
|---|---|
| [`OPERATIONS.md`](OPERATIONS.md) | **Always first.** Start, watch, stop, repair; the six rules; escalation policy |
| [`PLATFORM_STATUS.md`](PLATFORM_STATUS.md) | **Measured scoreboard** — what each platform actually submits, and why it stalls |
| [`GLOBAL_PORTALS.md`](GLOBAL_PORTALS.md) | Thirteen portal entries across ten markets; why they are one engine, not three |
| [`ATS_AND_BOARDS_PLAYBOOK.md`](ATS_AND_BOARDS_PLAYBOOK.md) | Working on Greenhouse / Lever / Ashby / Workable drivers |
| [`ATS_PLATFORMS.md`](ATS_PLATFORMS.md) | **The five employer ATS systems side by side** — Greenhouse, Lever, Ashby, Teamtailor, Hirex: feeds, URLs, recency, status |
| [`ATS_APPLICANT_GUIDE.md`](ATS_APPLICANT_GUIDE.md) | **The 13 ATS from the applicant's side** — feeds, backlog, keep/add/drop verdicts, and what the employer features mean for you |
| [`MYGREENHOUSE_PLAYBOOK.md`](MYGREENHOUSE_PLAYBOOK.md) | Working on `my.greenhouse.io` (the strongest board driver) |
| [`ZIPRECRUITER_PLAYBOOK.md`](ZIPRECRUITER_PLAYBOOK.md) | Working on ZipRecruiter modals and screening questions |
| [`WELLFOUND_PLAYBOOK.md`](WELLFOUND_PLAYBOOK.md) | Working on Wellfound; includes the active-application cap |
| [`WELLFOUND_API.md`](WELLFOUND_API.md) | Wellfound API/session detail |
| [`INDEED_PLAYBOOK.md`](INDEED_PLAYBOOK.md) | Working on Indeed; **§5 has the verified DOM facts and the reCAPTCHA finding** |
| [`SETUP_AND_CONFIG.md`](SETUP_AND_CONFIG.md) | First-time setup, `config.yaml`, answer bank format |
| [`PLATFORM_BLUEPRINT_AND_UPGRADES.md`](PLATFORM_BLUEPRINT_AND_UPGRADES.md) | Architecture and the upgrade path |
| [`QA_REPORT.md`](QA_REPORT.md) | Historical. Superseded by the counts in the top-level README |

## Reading the numbers

Every figure in `README.md` is recounted from `applications.csv`, never from memory. If a document
and the ledger disagree, the ledger wins — and the document is the thing to fix.

A skipped application is not a failure of the engine; it is data. Aggregate the skip reasons
before changing code, because the most common cause is a question phrasing the answer bank does
not cover, and that is a one-line fix worth dozens of applications.
