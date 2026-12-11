# Platform Status — measured 2026-12-11

Every number below comes from `applications.csv` (the ledger, one row per attempt) and
the run logs. Nothing here is estimated. "Today" means 2026-12-11.

## Scoreboard

| Platform | Submitted (all time) | Today | Skipped | Failed | Last attempt |
|---|---:|---:|---:|---:|---|
| ZipRecruiter | 1,951 | 361 | 9,913 | 22 | today |
| Wellfound | 274 | 4 | 1,949 | 135 | today |
| MyGreenhouse | 266 | 78 | 2,195 | 15 | today |
| Direct ATS | 113 | 68 | 481 | 1,196 | today |
| Indeed | 5 | 5 | 52 | 14 | today |
| Dice | 0 | 0 | 1 | 0 | 2026-12-07 |
| Built In | 0 | 0 | 1 | 0 | 2026-12-07 |

## Why each platform does or does not produce submissions

### ZipRecruiter — the volume engine
**Works.** 100 submissions per run is now routine; four targets of 100 hit today.

| Reason | Count | Meaning |
|---|---:|---|
| `unanswered_required_question` | 9,119 | bespoke screeners we cannot answer honestly |
| `unavailable_offsite_ats` | 473 | apply button leads to an employer site |
| `modal_incomplete_after_submit` | 251 | clicked submit, modal never confirmed |
| `already_applied` | 70 | dedupe working correctly |

### MyGreenhouse — steady, same wall as ZR
| Reason | Count |
|---|---:|
| `unanswered_required_question` | 2,192 |
| `mygreenhouse_no_confirmation` | 15 |
| `send_disabled` / `needs_login` | 3 / 3 |

### Wellfound — hard platform cap
| Reason | Count | Meaning |
|---|---:|---|
| `red_qualification_blocker` | 1,293 | experience-level gate the form enforces |
| `unavailable_offsite_ats` | 467 | routes to employer site |
| GraphQL errors on CreateJobApplication | 130 | **the 275 active-application ceiling** |
| `has_custom_questions_cover_letter_only` | 121 | asks for a cover letter we cannot auto-write |

Wellfound reports `Active Ongoing applications on account: 275` and refuses more. This
is a platform limit, not a bug. Only archiving/withdrawing old applications frees capacity.

### Direct ATS — works, but expensive per submission
| Reason | Count | Meaning |
|---|---:|---|
| `Page.goto` | 559 | navigation timeouts (DNS, stalled employer sites) |
| `greenhouse_validation` | 414 | required question left blank → form rejected |
| `ashby_unknown_result_after_submit` | 234 | submitted, page gives no readable proof |
| `no_submit_button` | 152 | form rendered without a submit control |

### Indeed — deliberately constrained
| Reason | Count | Meaning |
|---|---:|---|
| `unavailable_offsite_ats` | 37 | external employer destination |
| `Invalid status 'awaiting_submit'` | 13 | **ledger rejected the assisted-mode status** |
| `simplyhired_smartapply` | 10 | handoff into Indeed's SmartApply |

## The dominant blocker, measured

From 4,310 logged unanswered questions (891 unique), the top items:

| Question | Count | Class |
|---|---:|---|
| `custom_modal_fields` | 514 | ZR modal the parser could not read |
| `School` | 90 | Greenhouse autocomplete |
| US work authorization (all phrasings) | 132 | answerable |
| Government employee | 57 | answerable |
| Ethnicity | 43 | self-ID — never auto-filled |
| Veteran status | 61 | self-ID — never auto-filled |
| Gender | 23 | self-ID — never auto-filled |
| Phone country code | 34 | answerable |
| SMS/marketing consent | 45 | answerable |
| Security clearance | 41 | answerable |
| OFAC citizenship | 18 | answerable |
| "How did you hear about us?" | 18 | answerable |

**Self-identification (ethnicity, veteran, gender, disability, pronouns) is excluded on
purpose** — roughly 127 questions that will always show as skipped.

## Upgrades applied in this pass

1. **12 answer rules** added from the top clusters above (bank 470 → 482): authorization
   phrasings, government employee, clearance, OFAC, SMS consent, phone country code,
   "how did you hear", English proficiency, state, current location.
2. **Ledger status bug fixed** — `VALID_STATUSES` rejected `blocked` and `awaiting_submit`,
   so those rows raised instead of being recorded. 13 Indeed rows lost this way.
3. **`goto_with_retry`** — 3 attempts with backoff, wired into all five ATS drivers.
   559 navigation failures were the single largest ATS failure class.
4. **Phone sanitiser** — one dialable number, never a comma-joined list (caught in a live
   screenshot on an Indeed form).

## Upgrades still open, in order of value

| Blocker | Count | Plan |
|---|---:|---|
| `custom_modal_fields` | 514 | capture one failing ZR modal's DOM, then map its field types |
| Ashby/Workable unconfirmed submits | 368 | post-hoc check of the candidate application list |
| `School` autocomplete | 90 | native value setter + exact-match only, no click |
| Greenhouse `greenhouse_validation` | 414 | keep adding exact labels as the platform reports them |
| Wellfound 275 cap | — | requires user-approved archiving of stale applications |

## Honest summary

Two platforms carry the volume: ZipRecruiter (1,951 all time) and MyGreenhouse (266, 78
today). Direct ATS produces real submissions but fails on navigation and bespoke
questions more often than it succeeds. Wellfound is capped by the platform. Indeed is
constrained by policy and by SmartApply's multi-module flow.

The reusable lesson: every large failure class so far has been mechanical — a rejected
status enum, an untried navigation retry, a comma-joined phone, a consent overlay — not
the platforms refusing to cooperate.
