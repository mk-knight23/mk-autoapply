# NaukriGulf automation — research notes (2026-12-21)

Account: `teachdeepseek@gmail.com` (existing session in `user_data/`; profile 79% complete).

## Site structure (selectors & URLs)
| Area | URL / selector | Notes |
|---|---|---|
| Home / applied jobs | `/mnj/userProfile/myHome`, `/mnj/userProfile/whtma` | whtma = "Applied Jobs Summary" (`N Applied Jobs`, Easy Applies / External Applies counts) — the ground truth for submissions |
| Profile CV | `/mnj/userProfile/myCV` | sections: `cvHeadline`, `keyskills`, `professional`, `employment`, `itSkills`, `accomplishments`, `education`, `profileSummary`, `personal`, `desiredJob`, `cv` |
| Inline edit | `?section=<id>&edit=true&source=editProfile` | `cvHeadline` textarea#cvHeadline; keyskills input#keyskillsEdit; employment (designation/organization/city/startMonth/startYear/endMonth/endYear + #box "I currently work here"); education qualification→courseEdu→specEdu→instituteName/instituteLoc/passingYear; desiredJob desiredDesignation/desiredLocation/desiredIndustry; professional totalExperience/industryType/functionalArea/rad-* work level/currency/salaryAmt/rad-* availability; IT skill #name/#lastUsed/#totalYears/#totalMonths |
| Search pages | `https://www.naukrigulf.com/<keyword>-jobs-in-<city>[-N]` | `-2`, `-3` = page 2, 3; cards are `a.info-position`, job URL ends `-jid-<jobid>` |
| Job page | `...-jid-<jobid>` | has `Experience\nX - Y Years`, `Apply` button (`.ng-btn.jd-button.blue`), sometimes "Easy Apply" |
| Applied page | `/mnj/userProfile/whtma` | 14 → 21 applied during 12-21 testing; cards say "Application Submitted" |

## Apply flow (what actually happens)
1. Clicking **Apply** sends:
   `POST /spapply/jobapplier/apply/v2?locationId=80&nationality=`
   Headers: `content-type: application/json`, `accept: application/json`, `appid: 205`, `systemid: 2323`, `locationid: 80`, `device-type: desktop`, `client-type: web`
   Body: `{"xz":"","isFormBasedApply":"0","jobId":"<jid>","jobType":"WEB","source":"self","QUPChecked":"0","applyReadyStatus":"Y"}`
   Response (success): `{"status":200,"layerCode":200,"message":"You have Applied on the Job","layerData":null,"cqData":null}`
   → then the browser is redirected to `/jobseeker/simJobs?...` ("30 Similar Jobs") — the
   page text there does NOT say success; the API response is the reliable success signal.
2. Jobs with screening questions return `layerData`/`cqData` (`form_required`) → fall back
   to DOM click flow: click Apply → questions/gate page → fill → "Complete Profile" submit.
3. Incomplete profile gate: `register/page1?applyNotReady=1&...` — fields: employed radio,
   totalYear/totalMonths, designation, organization, wrkExpCountry/City, startMonth/Year,
   endMonth/Year, currency, salary, keySkills, name, city, nationality, phone ISD+number,
   gender; button `button:has-text('Complete Profile')`. Submitting completes profile +
   auto-applies and lands on simJobs success page.
4. **API-first applier** (`core/platforms/naukrigulf/driver.py`): pre-check page
   (experience range / expired) → claim company → `page.evaluate(fetch(...))` API call from
   job page context (session cookies) → classify response:
   - "applied" & no "already" → `submitted` (`naukrigulf_api_success`)
   - "already applied" → `skipped` (`already_applied`)
   - `cqData`/`layerData` → `form_required` → DOM fallback flow
5. External applies: NaukriGulf also lists employer-site applications ("External Applies"
   in whtma); those jobs' Apply leads to the employer page — route through
   `core/direct/engine.py` (Direct Career Apply) when encountered.

## Eligibility patterns
- Most UAE postings want 5–13 yrs; our profile is 3 yrs → `naukrigulf_experience_mismatch`
  pre-skips (no claim/click). Page shows `Experience\nX - Y Years`.
- Expired markers: "no longer available", "job expired", "no longer accepting", "position filled".
- `no_apply_button` was a hydration race (button renders after domcontentloaded) — now polled up to 8s.

## Rate limiting findings
- 100+ rapid discovery page loads triggered a transient `net::ERR_ABORTED` block for ~10 min.
- Mitigations: 1.5–3.5s pacing per job page; 3 consecutive network errors → 15-min cooldown
  file `logs/naukrigulf_cooldown.txt`; discovery only when <20 fresh queued jobs remain;
  page-closed errors (shared Chrome tabs) abort pass → worker retries with a fresh tab (6 passes).
- Network/browser failures are company_guard infra markers (do not burn companies).
- Cooldown file can be removed manually to resume immediately after confirming site reachable.

## Profile completion (79%)
Done: name, Pune location, +91 phone, CV headline, 15 key skills, professional (3 yrs,
IT-Software Services, Software Development, Non-Managerial, USD 10,000/mo, Immediately),
summary, B.Tech/Computers/M.S. Bidve 2022, 3 employments, desired job (AI/ML Engineer,
Dubai, IT-software), resume uploaded, gender Male, nationality Indian.
Open (needs user facts, not fabricated): DOB, marital status, religion, driving licence
(+ issuing country), alternate email/contact save bug on the combined personal form;
upload photo (4%), IT skills records (1%), desired designation chip (1%), per-employment
"Job Profile" fields (2%).

## Queue / discovery
`scripts/tools/discover_naukrigulf.py` — 12 keywords × dubai/abu-dhabi/uae × `-2/-3`
pages, UAE-only, AI-title regex, dedupe + company-guard prefilter. Ran 431 cards → 60 new;
queue now 122 records (~86 fresh after today's attempts).
