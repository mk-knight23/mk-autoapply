# Wellfound Playbook (`core/platforms/wellfound/`)

Isolated driver for high-throughput AI job applications on Wellfound using **in-page Apollo Persisted Queries** and **automatic blocker & screening-question handling** (zero match-scoring gates).

---

## Architecture & Key Rules

1. **Driver Package (`core/platforms/wellfound/`)**:
   - `driver.py`: `search_jobs`, `get_application_modal`, `answer_questions`, `build_application_payload`, `submit_application`, `apply_to_job`, `check_datadome_challenge`.
   - `graphql.py`: In-browser `fetch('/graphql', { credentials: 'include' })` with `X-Requested-With: XMLHttpRequest`, `X-CSRF-Token`, and exponential retry.
   - `external_client.py`: Optional `curl_cffi` (`chrome124`) client.
2. **Valid Slugged URLs Only**:
   - Wellfound returns `404` for bare `/jobs/<id>` URLs and `/preferences`. Always use full slugged URLs from `queue/wellfound.jsonl` (e.g., `https://wellfound.com/jobs/5008756-super-swe-ai-factory`) and `https://wellfound.com/profile/edit/preferences`!
3. **Permanent Skip Deduplication**:
   - `scripts/run.py` reads `red_qualification_blocker`, `unavailable_offsite_ats`, `already_applied`, and `ai_assessment_required` directly from `applications.csv` so re-runs skip permanently ineligible listings in `0ms` without wasting GraphQL requests.
4. **Custom Questions Enabled (`cover_letter_only: false`)**:
   - `JobListingQuestionOption` entries (`{"id": "237214", "option": "Yes"}`) map to `{"jobListingQuestionId": ..., "answer": "Yes", "jobListingQuestionOptionId": "237214"}`.
   - `SINGLE` & `MULTIPLE` choice questions resolve cleanly using `_option_matches` (fixing missing `jobListingQuestionOptionId` errors on relocation/custom options), and cleanly reject unmatched required choices before submission.
   - `NUMBER` and `DATE` questions coerce cleanly (digits extracted for `NUMBER`; `YYYY-MM-DD` today's date for immediate availability).
   - Built-in fallbacks auto-fill LinkedIn, GitHub, Portfolio/Public Artifact, Relocation, Timeline, and Preferred Name.
5. **Active Application Cap (~250–257 `Ongoing`), Non-Withdrawable Policy & Offsite ATS Harvest**:
   - Wellfound enforces a server-side active-application limit (observed live at **`257` `Ongoing` items** via `OngoingApplicationList`), returning `GraphQL errors during CreateJobApplication: Sorry, you've reached the maximum number of active applications.`
   - After Wellfound's ~3-minute `Scheduled -> Undo` grace window closes, Wellfound does **not** allow manual withdrawal or archiving of submitted `Pending` applications — pending slots free automatically as startups review/archive or expire after **14 days**.
   - Upgraded `run_wellfound()` checks live `Ongoing` count on startup via `get_ongoing_applications_count(page)`, excludes dead `does not exist` / `HTTP 404` listings permanently, prioritizes fresh unseen items first, submits immediately whenever slots reopen (`Onos Health`, `Seekr`), and otherwise switches cleanly after `3–5` cap responses into **persistent read-only offsite ATS harvesting** (up to `200` unseen listings tracked under `wellfound_harvested` in `queue_state.json`) capturing Greenhouse/Lever/Ashby/Workable links into `queue/ats_overflow.jsonl`.
6. **Wellfound Profile & Preferences (`/profile/edit/preferences`)**:
   - Expected salary `$120,000`, Contract + Full-Time enabled, Remote preference set, Resume (`resume.pdf`) uploaded on `/profile/edit/resume`.

---

## Commands

```bash
# 1. Scrape fresh AI/ML/Engineering listings into queue/wellfound.jsonl
.venv/bin/python scripts/scrape_wellfound.py

# 2. Dry-run 5 pending AI listings
.venv/bin/python scripts/run.py --platform wellfound --max 5

# 3. Live mass apply (--target-sent 100)
.venv/bin/python -u scripts/run.py --platform wellfound --send --target-sent 100
```

Related docs: [docs/WELLFOUND_API.md](WELLFOUND_API.md) | [docs/PLATFORM_BLUEPRINT_AND_UPGRADES.md](PLATFORM_BLUEPRINT_AND_UPGRADES.md)
