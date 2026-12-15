# The 13 ATS, from the applicant's side

The employer article (`13 Best ATS for Startups`) describes 13 systems from the **buyer's**
seat — pricing, pipeline features, AI screening. From the **applicant's** seat the same 13
are three things only: a **public job feed**, a **hosted form**, and a **screening layer**
that decides who gets read first.

This document turns each of them into an action for the engine: keep, build, or drop.

---

## 1. What the employer view changes for us

Four claims in that article matter to an applicant:

| Employer feature | What it means for you |
|---|---|
| **Anonymized review** (Greenhouse) — names, photos, addresses stripped | Your name is not what gets screened. The resume's content and the job-title match are. |
| **AI review against objective criteria** (Ashby) and **AI ranking on the org's own history** (Lever Talent Fit) | Keywords are no longer a hack — they are how the criteria are expressed. Mirror the posting's concrete skills and tools in the resume. |
| **Skills assessments written back into the ATS** (Codility/HackerRank via Ashby/Workable/Breezy) | Expect a test step. A good match still stalls without it. |
| **One-click posting to hundreds of boards** (SmartRecruiters, Workable) | The same vacancy appears on five sites. One application — not five — is the correct response. |

And one measured fact from our own ledger that beats any feature: applying **within 72
hours** responds at 29% against 17% after a week, and applying **direct on the employer's ATS**
at ~31% against 14% on a board. That is why the engine's job is to find the ATS link, not the
board listing.

---

## 2. The 13, with our backlog and verdict

Backlog = links to that ATS currently sitting in `queue/ats_overflow.jsonl` (2,326 rows,
2026-12-15). Feeds were tested live with `curl_cffi impersonate="chrome124"`.

| ATS | Applicant-visible feed (verified) | Backlog | Apply URL | Verdict |
|---|---|---:|---|---|
| **Greenhouse** | `boards-api.greenhouse.io/v1/boards/{token}/jobs` (+`?questions=true`) | 725 | `job-boards.greenhouse.io/{co}/jobs/{id}` | **KEEP — core** (driver) |
| **Ashby** | `api.ashbyhq.com/posting-api/job-board/{board}` | 541 | `jobs.ashbyhq.com/{co}/{uuid}` | **KEEP — core** (driver) |
| **Lever** | `api.lever.co/v0/postings/{site}?mode=json` | 186 | `jobs.lever.co/{co}/{uuid}/apply` | **KEEP — core** (driver) |
| **Workable** | `apply.workable.com/api/v1/widget/accounts/{slug}?details=true` | 17 | `apply.workable.com/{co}/j/{id}` | **KEEP** (driver exists) |
| **Breezy HR** | `https://{host}/json` → list with `published_date` | 17 | `breezy.hr/p/{id}` | **ADDED** discovery |
| **SmartRecruiters** | `api.smartrecruiters.com/v1/companies/{company}/postings` | 10 | `jobs.smartrecruiters.com/{company}/{id}` | **ADDED** discovery |
| **BambooHR** | `https://{host}/careers/list` → `result[]` | 8 | `{host}/careers/{id}` | **ADDED** discovery |
| **Recruitee** | `https://{host}/api/offers/` → JSON | 1 | `{host}/o/{slug}` | **DEFER** — feed works, backlog 1 |
| **JazzHR** | none — career pages are HTML (`{co}.applytojob.com`) | 14 | HTML form | **SKIP** — no feed, HTML only |
| **GoHire** | none found | 1 | `jobs.gohire.io/{co}` | **DROP** |
| **Recruiterbox** | none found | 2 | `{co}.recruiterbox.com/jobs/` | **DROP** |
| **Jobvite** | none tested | 0 | — | **DROP** |
| **Comeet** | none tested | 0 | — | **DROP** |

Rules applied: a feed that costs one HTTP call and has >5 backlog → build; 0–2 backlog → drop
until a real employer appears; no machine-readable feed → skip regardless of backlog (JazzHR).

---

## 3. What was built from this analysis (2026-12-15)

`core/platforms/ats_secondary/client.py` — three parsers, all verified:

- **Breezy** `GET {host}/json` → `id`, `name`, `url`, `published_date`, `location`, `company`
  (e.g. certivo 3 open).
- **SmartRecruiters** `GET api.smartrecruiters.com/v1/companies/{company}/postings` →
  `totalFound`, `content[]` with `id`, `name`, `releasedDate`, `location`, `ref` (Mirantis 91).
- **BambooHR** `GET {host}/careers/list` → `result[]` with `id`, `jobOpeningName`, `location`,
  `isRemote` (wheel 5; no dated field).

`scripts/scrape/scrape_ats_secondary.py` seeds itself from companies **already in our queue** —
no directory needed. First run:

```
seeds: smartrecruiters=7  breezy=12  bamboohr=8   (27 boards)
fetched=784   role-matched=108   queued=108
```

`classify_ats()` now recognises `breezy.hr`, `smartrecruiters.com`, `bamboohr.com` (plus the
earlier `teamtailor.com`).

---

## 4. What to do on the application side (from the same article)

1. **Go to the ATS, not the board.** Every one of these 13 is reachable directly; boards only
   hand you to it anyway (and the ATS is the ~31% channel).
2. **Mirror the posting's skills in the resume.** Greenhouse screens anonymized and Ashby ranks
   against objective criteria — the words in the job description are the criteria.
3. **Apply inside 72 hours.** Measured 29% vs 17%; the feeds above carry the dates, so the
   pipeline sorts by `posted_at`.
4. **Do the assessment when asked** (Codility/HackerRank integrations on Ashby, Workable,
   Breezy). Skipping it is the cheapest rejection there is.
5. **One job, one application.** SmartRecruiters/Workable syndicate to hundreds of boards —
   our ledger dedupe by company+title exists exactly because of that.
6. **Don't build for the tail.** Jobvite/Comeet/GoHire/Recruiterbox/JazzHR have 0–14 links
   between them; a driver there is cost without volume.

---

## 5. Status after this pass

| Kept (feed + driver) | Kept (feed, discovery only) | Deferred | Dropped from plan |
|---|---|---|---|
| Greenhouse, Ashby, Lever, Workable | Breezy, SmartRecruiters, BambooHR, Teamtailor, HiringCafe (MCP) | Recruitee | JazzHR, GoHire, Recruiterbox, Jobvite, Comeet |

Queue after the sweep: **2,326 → 2,434** (108 new from 27 secondary boards), each row carrying
`posted_at` so the 3-day window and recency ordering work unchanged.
