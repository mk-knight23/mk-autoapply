# Platform Status — measured 2026-12-15

Every number below comes from `applications.csv` (one row per attempt) and the run logs.
Nothing here is estimated. All-time totals at 2026-12-15 12:09 IST (ledger 21,595 rows).

## Scoreboard

| Platform | Submitted | Skipped | Failed | Total rows | Class | Verdict |
|---|---:|---:|---:|---:|---|---|
| ZipRecruiter | 1,993 | 10,578 | 23 | 12,612 | `FULL_AUTO` | volume engine; rate-limits after ~300/day |
| MyGreenhouse | 289 | 3,212 | 22 | 3,526 | `FULL_AUTO` | steady producer |
| Wellfound | 274 | 1,949 | 135 | 2,370 | `FULL_AUTO` | account cap (275 active) |
| Direct ATS | 173 | 788 | 1,577 | 2,539 | `FULL_AUTO` | v2.1.6 fixed the form-fill wall |
| Indeed | 49 | 279 | 27 | 362 | `FULL_AUTO` | flow solved, on-platform inventory exhausted |
| Glassdoor | 24 | 143 | 6 | 177 | `FULL_AUTO` | routed through the Indeed engine |
| SimplyHired | 0 | 5 | 2 | 7 | `ASSISTED` | duplicates of Indeed |
| Dice / BuiltIn | 0 | 2 | 0 | 2 | `IMPLEMENTED_UNTESTED` | full drivers exist (`dice/driver.py`, `builtin/driver.py`); no tests, no live evidence |
| **Total** | **2,802** | **16,956** | **1,792** | **21,595** | | + 41 dry-run, 4 blocked |

Recent days (submitted): 12-11 **522** · 12-12 **67** · 12-13 **21** · 12-14 **23** ·
12-15 **76** (through 12:09 IST).

The 522 day is the honest peak: three shallow, high-yield queues ran dry in one day.
12-15 is the first day since then where the direct-ATS pool is producing at a useful rate
again, after the v2.1.6 form-fill fixes.

## 2026-12-15 — the direct-ATS wall, diagnosed and fixed (v2.1.6)

The 10:00–11:03 window failed 136 of 158 direct-ATS attempts. Root causes, each reproduced on
the live pages:

| Failure (ledger reason) | Cause | Fix |
|---|---|---|
| `greenhouse_validation: First Name*` | Chrome autofill prefilled `KAZI`; `fill("Kazi")` left `KAZIKazi` | `safe_fill_text` clears after focus, reads the value back, retries with keystrokes |
| `Degree*` ×17, `Country of Residence*`, `preferred name?*`, `highest level of education?*` | react-select inside a tall `#grnhse_iframe` never satisfies Playwright's stability check; a page-wide option query also matched the phone picker and stalled 30s | keyboard pick (focus → ArrowDown → option → Enter), listbox-scoped options, one-shot JS option reads, selection verified |
| `Page.goto: Target page… has been closed` ×76 | shared Chrome restarted mid-run and the runner kept iterating | runner stops on a closed browser and leaves remaining vacancies pending |
| `Country of Residence*` (Babylist), `In which province are you located?*` (Innodata) | picker only offers US/Canada or Canadian provinces; candidate is in India | pre-submit check returns `skipped: required_field_empty: <label>` instead of a wasted submit; honest skip |
| `no_submit_button` (Verkada, Spotify, Cohere, Coinbase, Stripe) | closed postings: 404 / "no longer open" / "Job not found" | `is_expired_posting()` → `skipped: expired_posting`, excluded from retries |
| U.S. state picker answered `Illinois` | fuzzy bank matched "Do you reside in Poland?" → No, then the first option was clicked | U.S.-state/Canadian-province pickers resolve to `Outside US (India)`; no arbitrary option chosen |
| Ashby `Your form needs corrections` | generic server error hiding the blank question | shared pre-submit check reports the exact blank question; Ashby uses it too |
| Cover-letter placeholders (`Hi your team team — I'm your name`) | `generate()` never read the profile | candidate fields come from `profile.json` |

Measured effect on the direct-ATS queue the same morning:

| Window (IST) | Code | Submitted | Skipped | Failed |
|---|---|---:|---:|---:|
| 11:03–11:29 | pre-2.1.6 | 13 | 7 | 55 |
| 11:29–11:54 | 2.1.6 partial | 8 | 61 | 9 |
| 11:54–11:58 | + Ashby pre-submit check | 3 | 8 | 3 |
| 11:59–12:02 | 2.1.6 final (stopped for deploy) | 2 | 21 | 3 |

## Why each platform does or does not produce submissions

### ZipRecruiter — the volume engine
Own screener modal, answer bank plus intent rules for authorization/sponsorship/opt-in,
and question-text normalisation.

| Reason (since 2026-12-14) | Count | Meaning |
|---|---:|---|
| `unanswered_required_question: custom_modal_fields` | 130 | modal renders a control shape the driver does not fill yet |
| `unavailable_offsite_ats` | 35 | apply button leads to an employer site |
| `unanswered_required_question` (authorization / government / ethnicity) | 70 | required screener the modal could not commit; unresolved ones now write a DOM diagnostic to `logs/zr_modal_dump.json` |

All-time ZipRecruiter history remains: 9,119 `unanswered_required_question`, 473
`unavailable_offsite_ats`, 251 `modal_incomplete_after_submit`, 70 `already_applied`.

**2026-12-14 regression note:** ZR submits one application then dies with
`TargetClosedError: Locator.count: Target page… has been closed` while Chrome stays healthy.
The driver guards closed pages during search navigation but not yet during the apply walk.
Worked around by raising the supervisor's attempt budget.

### MyGreenhouse — steady
| Reason (since 2026-12-14) | Count |
|---|---:|
| `unanswered_required_question: School*` | 88 |
| `Highest Diploma/qualification achieved *` | 9 |
| `Identity Verification: To protect our candidates…` | 9 |
| `Eligibility to Work*` | 9 |
| `State*` | 9 |
| `What is your target salary?*` | 9 |

### Wellfound — hard platform cap (275 active applications per account)

| Reason | Count | Meaning |
|---|---:|---|
| `red_qualification_blocker` | 1,293 | experience-level gate the form enforces |
| `unavailable_offsite_ats` | 467 | routes to employer site |
| GraphQL errors on CreateJobApplication | 130 | **the 275 active-application ceiling** |
| `has_custom_questions_cover_letter_only` | 121 | asks for a cover letter we cannot auto-write |

Wellfound reports `Active Ongoing applications on account: 275` and refuses more. A platform
limit, not a bug. Only archiving old applications frees capacity — never done without approval.

### Direct ATS (Greenhouse / Lever / Ashby / Workable) — 2,369-link overflow queue

All-time failed/skipped reasons — the historical record behind the 2.1.6 fixes:

| Reason | Count |
|---|---:|
| `Page.goto: Target page… has been closed` | 699 |
| `ashby_unknown_result_after_submit` | 359 |
| `no_submit_button` | 193 |
| `captcha_after_submit` | 179 |
| `ashby_no_confirmation` | 112 |
| `greenhouse_validation: School*` | 97 |
| `ashby_validation: Your form needs corrections` | 68 |
| `greenhouse_validation: Are you open to working in-person…` | 68 |
| `greenhouse_validation: Are you legally authorized to work…` | 48 |
| `greenhouse_validation: How did you hear about this job?*` | 22 |
| `greenhouse_validation: Degree*` | 22 |

Since v2.1.6 validation, expired-link and no-submit cases mostly become named skips
(`required_field_empty: <question>`) or `expired_posting`; ambiguous outcomes
(`ashby_unknown_result_after_submit`, `captcha_after_submit`) are still never retried.
`validation` / `no_submit_button` outcomes are retried at most twice; a
`required_field_empty` skip is retried at most once and only while the question is answerable.

### Indeed — flow solved, inventory exhausted
The wizard is fully drivable: phone sanitising, dial-code matching the number rather than the
job's market, confirmation read from the tab the wizard opens.

| Reason (since 2026-12-14) | Count |
|---|---:|
| `unavailable_offsite_ats` | 88 |
| `modal_incomplete_after_submit` | 11 |

All-time Indeed: 49 submitted, 279 skipped, 27 failed. The binding constraint is supply:
remaining listings route to the employer's own site.

### Glassdoor / SimplyHired — portal handoff into Indeed
Glassdoor: 24 submitted, 4 captcha-blocked, 6 failed. SimplyHired listings duplicate Indeed
jobs already submitted (`applybyapplyablejobid` → "You've already applied to this job").

## The dominant blocker, measured

From 4,310 logged unanswered questions (891 unique) as of 12-14; today's unknown bank holds
535 questions. Highest-volume classes: ZipRecruiter `custom_modal_fields` (130 since 12-14),
Greenhouse `School*` (88 since 12-14), US work authorization phrasings, government-employee
questions, self-identification (never auto-filled on purpose).

**Self-identification (ethnicity, veteran, gender, disability, pronouns) is excluded on
purpose** — those questions will always show as skipped without a human answer.

## Upgrades applied 2026-12-12 → 12-14 (historical)

1. **Indeed wizard fixed** — non-empty named fields are replaced rather than skipped, the
   phone is reduced to one dialable number, the dial code is derived from the number's prefix.
2. **Confirmation across tabs** — the wizard opens its own tab; real submissions were logged
   as `modal_incomplete_after_submit`.
3. **Portal handoff** — Glassdoor and SimplyHired delegate into the Indeed engine.
4. **Rate-limit detection** — a 429 wizard shell is classified `blocked / rate_limited`.
5. **`already_applied` detection** with a short poll, checked after the success check.
6. **Resume page-navigation radios** no longer treated as a question.
7. **Continue button** chosen by visibility and enabled state.
8. **`--never-skip` free text** — declined-answer `N/A`, never for yes/no or self-ID.
9. **Country-aware work authorization** — yes within the profile's own country.
10. **Ten Glassdoor markets + three SimplyHired markets** as host tables.
11. **Submit hardening** — direct DOM click when the pointer is intercepted.
12. **Tab hygiene** — submitted tabs close; 24 open tabs previously wedged CDP entirely.

## Upgrades still open, in order of value

| Blocker | Count | Plan |
|---|---:|---|
| ZR modal control shape (`custom_modal_fields`) | 130 since 12-14 | diagnostic dump added in v2.1.6; map the field shape from one captured sample |
| Ashby generic validation that passes the empty-required check | 3–6 per run | extract per-field Ashby error labels and include them in the reason |
| Greenhouse `School*` autocomplete | 97 all-time | native value setter + exact match, no click |
| MyGreenhouse custom combobox resolver | ~3,200 all-time skips | route through shared react-select keyboard picker |
| Glassdoor factual questions | ~200 listings | needs the user's authorization/notice/salary facts |
| ZR `TargetClosedError` after one submit | every attempt | guard the apply walk like the search navigation |
| Ashby/Workable unconfirmed submits | 359 + 112 | post-hoc check of the candidate application list |

## Honest summary

Two platforms carry the volume: ZipRecruiter (1,993 all-time) and MyGreenhouse (289).
Direct ATS is now the fastest-improving channel: 173 confirmed submissions all-time, with the
form-fill wall that blocked it on 2026-12-15 morning removed and verified on live pages
(Pinterest, Meridial, Nebius, Verkada, Spotify, Cohere, Notion, Babylist, Innodata).
Wellfound is capped by the platform itself. Indeed is solved and empty.

The reusable lesson holds: every large failure class has been mechanical — a rejected status
enum, an untried navigation retry, a comma-joined phone, a consent overlay, a hidden duplicate
button, a react-select in a tall iframe, Chrome autofill — not the platforms refusing to
cooperate. The one genuine wall is factual: questions only the candidate can answer.
