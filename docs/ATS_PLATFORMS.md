# Employer ATS platforms — Greenhouse, Lever, Ashby, Teamtailor, Hirex

What these five systems are, what they share, and how the engine uses each one.
All facts below were verified against the live endpoints on 2026-12-15.

---

## 1. What they have in common

Five products, one shape:

| Layer | Shared across all of them |
|---|---|
| **Discovery** | A public, read-only job list per employer (or, for Hirex/Hirex only, a client-rendered board) |
| **Identity** | Job URL = `host/…/<company>/<job-id>`; the job id is stable and numeric or UUID |
| **Apply** | A hosted HTML application form at the employer's tenant; **no public submit API** |
| **Fields** | Name, email, phone, resume/CV upload, LinkedIn/GitHub/portfolio, cover letter, employer-specific questions, consent checkboxes |
| **Recency** | Publication date is on the discovery payload (Teamtailor `date_published`, Ashby `publishedAt`, Lever `createdAt` ms, Greenhouse `first_published`/`updated_at`) |

**The consequence for this engine:** every one of them is *discovery JSON + a browser form*.
That is why one generic ATS apply driver (fill → confirm → submit) covers them, and why the
per-ATS code is only selectors, not architecture.

---

## 2. The five, side by side

| ATS | Discovery endpoint | Apply URL shape | Recency field | Status in engine |
|---|---|---|---|---|
| **Greenhouse** | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs` (also `/jobs/{id}?questions=true` — exposes the actual field list) | `job-boards.greenhouse.io/{co}/jobs/{id}` or `boards.greenhouse.io/{co}/jobs/{id}`; embedded `?gh_jid=` on company domains | `first_published` / `updated_at` | **driver exists** (`ats/greenhouse.py`); 725 links queued, drained |
| **Lever** | `https://api.lever.co/v0/postings/{site}?mode=json` | `jobs.lever.co/{co}/{uuid}` → append `/apply` | `createdAt` (epoch **ms**) | **driver exists** (`ats/lever.py`); 186 queued |
| **Ashby** | `https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | `jobs.ashbyhq.com/{co}/{uuid}` | `publishedAt` | **driver exists** (`ats/ashby.py`); 541 queued |
| **Teamtailor** | `https://{tenant}/jobs.json` — JSON Feed 1.1, no key, 100/page, follow `next_url`; id = `_jobposting.identifier.value` (numeric) | `{tenant}/jobs/{numeric}-{slug}` → `/applications/new` | `date_published` (also `validThrough`) | **discovery built 2026-12-15** (`teamtailor/client.py`, `scrape_teamtailor.py`); apply driver pending a live form probe |
| **Hirex** (gethirex.com) | None public — `app.gethirex.com/o/{org}/` is a client-rendered HTML app; no JSON feed, no API route in its JS bundle | `app.gethirex.com/o/{org}/…` | not exposed | **researched, not built** — 0 in backlog, no machine-readable surface |

Notes that mattered in practice:

- **Teamtailor has two IDs.** `id` is a UUID and `_jobposting.identifier.value` is the numeric id
  in the URL. Use the numeric; falling back to the UUID gives the same job two identities.
- **Lever's `createdAt` is epoch milliseconds**, not seconds — divide by 1000.
- **Greenhouse's `?questions=true`** returns the employer's application field definitions —
  the cheapest way to know what a given form will ask before opening it.
- **Ashby's `includeCompensation=true`** is the only one of the five that returns salary.
- **No remote flag** on Teamtailor (RSS `/jobs.rss` carries work mode); Ashby returns workplaceType.
- Custom domains: Teamtailor on `careers.acme.com` still serves `/jobs.json`; Greenhouse embedded
  on a company domain is detected by `gh_jid=`.

---

## 3. How the engine uses them

```
Greenhouse / Lever / Ashby / Teamtailor discovery
        │
        ▼
queue/ats_overflow.jsonl   {ats, source, title, company, url, posted_at}
        │
        ▼
run.py --platform ats  ──► core/platforms/ats/overflow.py
        │                        ├── greenhouse.apply_to_job
        │                        ├── lever.apply_to_job
        │                        ├── ashby.apply_to_job
        │                        ├── workable.apply_to_job
        │                        └── teamtailor (pending)
        ▼
applications.csv   submitted / skipped / failed / blocked  (+ evidence)
```

- **Discovery**: `scripts/scrape/scrape_ats_boards.py` (Greenhouse, Lever, Ashby),
  `scripts/scrape/scrape_teamtailor.py` (Teamtailor), plus employer links that Indeed and
  ZipRecruiter surface as offsite (`record_overflow_url`).
- **Recency**: every queue row now carries `posted_at`; the 3-day window is a filter on that
  field, not a deletion.
- **Dedupe**: URL is the key across discovery sources; ledger company+title catches the same
  vacancy reused on another board.
- **Classification**: `classify_ats(url)` → greenhouse / lever / ashby / workable / teamtailor /
  other. Backlog today: Greenhouse 725 · Ashby 541 · Lever 186 · Workable 17 · Teamtailor 5.

---

## 4. Known behaviour and limits

- **Greenhouse** is the most reliable of the five: it validates loudly (`greenhouse_validation`)
  and confirms cleanly. Prefer it when choosing which employer link to chase (measured 4/4 on a
  fresh 3-day batch).
- **Ashby** submits but the confirmation page is often unreadable → `ashby_unknown_result_after_submit`
  (6 of 7 on the same batch). Excluded from retries to prevent duplicates.
- **Lever** confirmation text is inconsistent between tenants; submit detection uses the
  post-submit page text.
- **Teamtailor** forms are plain HTML with a CV upload and a few consent checkboxes — the apply
  driver is a small variant of Lever's, pending one live form dump.
- **Hirex** career sites are JS-rendered with no feed; it would need a browser scrape just to
  discover, and it has zero backlog — not worth building until a real employer on it appears.

---

## 5. What is common enough to reuse (the lesson)

Every ATS above is: **a public read-only JSON feed + a private HTML form**. So:

1. Discovery is cheap and safe — no browser, no login, no rate limit worth worrying about.
2. Applying is the only fragile part — one generic driver pattern: open form → fill known
   fields from `profile.json`/`answers.json` → upload the resume → tick required consents →
   submit → require positive confirmation evidence.
3. The recency field and the numeric job id are the two schema details that vary; normalise
   both at the discovery boundary and everything downstream is identical.
