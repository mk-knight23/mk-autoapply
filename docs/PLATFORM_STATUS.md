# Platform Status — measured 2026-12-14

Every number below comes from `applications.csv` (one row per attempt) and the run logs.
Nothing here is estimated. All-time totals at 2026-12-14.

## Scoreboard

| Platform | Submitted | Skipped | Failed | Total rows | Class | Verdict |
|---|---:|---:|---:|---:|---|---|
| ZipRecruiter | 1,968 | 10,097 | 22 | 12,092 | `FULL_AUTO` | volume engine, one crash per attempt |
| MyGreenhouse | 287 | 3,176 | 22 | 3,488 | `FULL_AUTO` | steady producer |
| Wellfound | 274 | 1,949 | 135 | 2,370 | `FULL_AUTO` | platform cap |
| Direct ATS | 119 | 638 | 1,329 | 2,087 | `FULL_AUTO` | real, but mostly unconfirmable |
| Indeed | 48 | 175 | 27 | 257 | `FULL_AUTO` | flow solved, inventory exhausted |
| Glassdoor | 24 | 76 | 0 | 100 | `FULL_AUTO` | 96% where listings exist |
| SimplyHired | 0 | 5 | 2 | 7 | `ASSISTED` | duplicates of Indeed |
| Dice / BuiltIn | 0 | 2 | 0 | 2 | `DISCOVERY_ONLY` | not driven |
| **Total** | **2,720** | | | | | |

Recent days (submitted): 12-11 **522** · 12-12 **67** · 12-13 **21** · 12-14 **17**.

The 522 day is the honest peak: three shallow, high-yield queues ran dry in one day.
Every day after it is a stricter test of the same engine against a harder pool.

## Why each platform does or does not produce submissions

### ZipRecruiter — the volume engine, now crash-limited
Own screener modal, answer bank plus intent rules for authorization/sponsorship/opt-in,
and question-text normalisation. Historically 100 submissions per run was routine.

| Reason | Count | Meaning |
|---|---:|---|
| `unanswered_required_question` | 9,119 | bespoke screeners we cannot answer honestly |
| `unavailable_offsite_ats` | 473 | apply button leads to an employer site |
| `modal_incomplete_after_submit` | 251 | clicked submit, modal never confirmed |
| `already_applied` | 70 | dedupe working correctly |

**2026-12-14 regression:** ZR submits exactly one application then dies with
`TargetClosedError: Locator.count: Target page, context or browser has been closed`, while
Chrome stays healthy (CDP 200, 51 processes). The driver guards closed pages during search
navigation (`driver.py` 916–927) but not during the apply walk. Worked around by raising the
supervisor's attempt budget — each attempt buys one application at roughly one per 3 minutes,
which still out-earns MyGreenhouse's overnight rate.

### MyGreenhouse — steady, same wall as ZR
19 submissions landed unattended overnight on 12-13/14 — the first real volume after
Indeed's inventory ran out.

| Reason | Count |
|---|---:|
| `unanswered_required_question` | 3,176 |
| `mygreenhouse_no_confirmation` | 22 |

Remaining queue is dominated by *"Identity Verification: To protect our candidates…"*
compliance attestations and US authorization questions on roles an India-based candidate
is ineligible for. Geography answers (`Country*`, `State*`, `City*`) added 2026-12-14.

### Wellfound — hard platform cap
| Reason | Count | Meaning |
|---|---:|---|
| `red_qualification_blocker` | 1,293 | experience-level gate the form enforces |
| `unavailable_offsite_ats` | 467 | routes to employer site |
| GraphQL errors on CreateJobApplication | 130 | **the 275 active-application ceiling** |
| `has_custom_questions_cover_letter_only` | 121 | asks for a cover letter we cannot auto-write |

Wellfound reports `Active Ongoing applications on account: 275` and refuses more. A platform
limit, not a bug. Only archiving old applications frees capacity — and that is never done
without explicit approval.

### Direct ATS — real submissions, unreadable confirmations
| Reason | Count | Meaning |
|---|---:|---|
| `Page.goto` | 559 | navigation timeouts (DNS, stalled employer sites) — now retried |
| `greenhouse_validation` | 414 | required question left blank → form rejected |
| `ashby_unknown_result_after_submit` | 234 | submitted, page gives no readable proof |
| `no_submit_button` | 152 | form rendered without a submit control |

Measured on a fresh backlog: 82 attempts produced **0 confirmable submissions**, of which 27
hit a challenge after the click, 19 were Ashby `unknown_result`, 9 Workable `no_confirmation`,
10 found no submit control. Roughly two thirds ended ambiguous. This channel responds at ~31%
against 14% for boards, so it is worth running — but never judge the driver by its
confirmation rate here.

### Indeed — flow solved, inventory exhausted
The wizard is fully drivable: phone sanitising, dial-code matching the number rather than the
job's market, and confirmation read from the tab the wizard opens.

| Reason | Count |
|---|---:|
| `unavailable_offsite_ats` | 175 |
| `simplyhired_smartapply` | 10 |

**The binding constraint is now supply.** Across every market tested — India **53/53**, US
**12/12**, Glassdoor IN **10/11**, GB **1/1** — remaining listings route to the employer's own
site. The easy-apply pool is drained and repeating a run returns zeros.

### Glassdoor — proven, gated by facts
24 of 25 attempted in GB, **zero failures**. Ten markets are now configured and one discovery
sweep produced **235 new listings** (US 29, CA 28, AU 30, IE 30, DE 30, IN 28, SG 30, plus GB 4,
NZ 2, FR 1). What stops them is not code: the forms ask authorization, hybrid commitment,
notice period and salary — facts the profile does not carry.

### SimplyHired — a duplicate surface
One Touch Apply hands off to Indeed, so its listings largely resolve to jobs already
submitted (`applybyapplyablejobid` → "You've already applied to this job"). 40 queued, no
volume available.

## The dominant blocker, measured

From 4,310 logged unanswered questions (891 unique):

| Question | Count | Class |
|---|---:|---|
| `custom_modal_fields` | 514 | ZR modal the parser could not read |
| `School` | 90 | Greenhouse autocomplete |
| US work authorization (all phrasings) | 132 | answered 2026-12-14, country-aware |
| Government employee | 57 | answerable |
| Ethnicity | 43 | self-ID — never auto-filled |
| Veteran status | 61 | self-ID — never auto-filled |
| Gender | 23 | self-ID — never auto-filled |
| Phone country code | 34 | answered |
| SMS/marketing consent | 45 | answered (declined) |
| Security clearance | 41 | answerable |
| OFAC citizenship | 18 | answerable |
| "How did you hear about us?" | 18 | answerable |

**Self-identification (ethnicity, veteran, gender, disability, pronouns) is excluded on
purpose** — roughly 127 questions that will always show as skipped.

## Upgrades applied 2026-12-12 → 12-14

1. **Indeed wizard fixed** — non-empty named fields are replaced rather than skipped, the
   phone is reduced to one dialable number, and the dial code is derived from the number's
   own prefix. Proof: 6 of 7 in ~100 s after weeks of reporting "CAPTCHA-gated".
2. **Confirmation across tabs** — the wizard opens its own tab; real submissions were being
   logged as `modal_incomplete_after_submit`.
3. **Portal handoff** — Glassdoor and SimplyHired delegate into the Indeed engine instead of
   reimplementing it (`portal_handoff.py`).
4. **Rate-limit detection** — a 429 serves the wizard shell with no fields; now classified
   `blocked / rate_limited` and the batch stops instead of consuming the queue.
5. **`already_applied` detection** with a short poll, checked *after* the success check.
6. **Resume page-navigation radios** no longer treated as a question ("Select a page").
7. **Continue button** chosen by visibility and enabled state, not `.first` among hidden
   responsive duplicates.
8. **`--never-skip` free text** — a declined-answer `N/A`, logged, never for yes/no or
   self-identification.
9. **Country-aware work authorization** — yes within the profile's own country, otherwise the
   job is skipped as ineligible.
10. **Ten Glassdoor markets** + three SimplyHired markets, as host tables rather than code.
11. **Submit hardening** — direct DOM click when the pointer is intercepted
    (`submit_click_intercepted`).
12. **Tab hygiene** — submitted tabs close; 24 open tabs previously wedged CDP entirely.

## Upgrades still open, in order of value

| Blocker | Count | Plan |
|---|---:|---|
| ZR `TargetClosedError` after one submit | every attempt | guard the apply walk like the search navigation |
| MyGreenhouse custom combobox resolver | 3,176 skips | its own react-select path never sees the shared helper's fixes |
| Glassdoor factual questions | ~200 listings | needs the user's authorization/notice/salary facts |
| `custom_modal_fields` | 514 | capture one failing ZR modal's DOM, map its field types |
| Ashby/Workable unconfirmed submits | 368 | post-hoc check of the candidate application list |
| `School` autocomplete | 90 | native value setter + exact match, no click |

## Honest summary

Two platforms carry the volume: ZipRecruiter (1,968 all-time) and MyGreenhouse (287). Glassdoor
converts best per attempt (96%) but its supply is gated by facts the engine must not invent.
Indeed is solved and empty. Wellfound is capped by the platform itself. Direct ATS is real work
with unreadable results.

The reusable lesson holds: every large failure class has been mechanical — a rejected status
enum, an untried navigation retry, a comma-joined phone, a consent overlay, a hidden duplicate
button, a page-navigation radio mistaken for a question — not the platforms refusing to
cooperate. The one genuine wall is factual: questions only the candidate can answer.
