# Documentation index

Start with the runbook, then read the playbook for whichever platform you are touching.

| File | Read it when |
|---|---|
| [`PRODUCT_BOUNDARIES.md`](PRODUCT_BOUNDARIES.md) | **Scope contract.** AutoApply = Product 01 (discover → fill → apply → verify, owns the ledger); MK Gmail Handler = Product 02 (post-application email). Fixed nine-platform scope |
| [`MULTI_CANDIDATE.md`](MULTI_CANDIDATE.md) | Multi-candidate architecture (`CandidateContext`), isolated workspaces, `MK-0001` migration/rollback, CLI & Private Operations Console |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | How the engine fits together: orchestrator, browser layer, form engine, answer engine, drivers, profile gate, ledger, website |
| [`PROFILE_FIRST.md`](PROFILE_FIRST.md) | Profile-first gate: verify/upgrade the platform profile before applying; adapters and CLI |
| [`ROADMAP.md`](ROADMAP.md) | What shipped through v1.0.0 and the next priorities |
| [`RELEASE_PROCESS.md`](RELEASE_PROCESS.md) | Versioning (+0.0.1 per tested release), release checklist, tag + GitHub release |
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
