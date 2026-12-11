# Indeed Apply — how the flow actually works

Measured on a live account, December 2026, across UK/US/CA/IN/SG/AE. This is the working
model; everything else in the repository that touches Indeed depends on it.

## The three portals are one engine

| Portal | What its apply button really does |
|---|---|
| **Indeed** | `smartapply.indeed.com/beta/indeedapply/form/...` — the wizard |
| **Glassdoor** | Easy Apply requires a connected Indeed account and renders the same wizard, in nested cross-origin frames or a new tab |
| **SimplyHired** | "One Touch Apply" hands off to Indeed during the click; "Apply Now" leaves for the employer |

Consequence: **one submission engine, three front doors.** Glassdoor and SimplyHired are
routing problems (`core/platforms/portal_handoff.py`), not separate drivers.

## The step machine

Steps are identified by the URL slug, and the percentage is only a progress hint:

```
/form/contact-info-module            13-14%
/form/ooc-question                   25%     work authorisation for the job's country
/form/resume-selection-module/...    38%
/form/questions-module/questions/N   43-70%  screeners (often several)
/form/review-module                 100%
/form/post-apply                     done
```

Loop with a `max_steps` guard; treat `(url, percent)` unchanged after a click as a stall.

## Two bugs that looked like a CAPTCHA gate

The flow froze at 13% for days. The page said it plainly, once we dumped state instead of
guessing:

```
Add a valid phone number to continue
phone field: "+91 …, +971 …, +1 …"     dial-code selector: +44
```

**1. Contaminated phone value.** Indeed pre-fills the contact module, and React inputs
*append* on repeated `fill()`, so every run added another number. The filler also skipped
any field that already had a value — so the bad value was never corrected. Fix:
replace non-empty named fields too, and reduce the value to one dialable number.

**2. Dial-code mismatch.** The selector defaults to the job's country (`+44` for a UK
posting) while the candidate's number is `+91`/`+1`. Validation rejects it and Continue
does nothing. Fix: point the selector at the **number's** country, never the posting's.

With both fixed, the same job advanced 13% → 25% → 38% → 100% in one pass.

## The confirmation lives in another tab

The wizard opens its own tab. A driver that keeps clicking on the original page reloads the
module and — worse — checks the wrong document for the confirmation, recording a **real
submission as `modal_incomplete_after_submit`**. Measured: the first fixed run submitted
successfully and was logged as a skip.

Rules:

- after the apply click, poll up to ~15 s for the `smartapply.indeed.com` tab and drive it;
- check **every** open tab for `/post-apply` before deciding the outcome;
- the confirmation is a URL and a title (`Your application has been submitted | Indeed`),
  not body copy alone.

## Screeners

Two shapes, both handled in `_fill_smartapply_step`:

- **Radio groups** named `q_<md5>` (and `work-authorization-question-*`), whose option
  labels are frequently `True`/`False`, not `Yes`/`No`. Match aliases
  (`yes|true|y`, `no|false|n`) against the option's own label.
- **Custom listboxes** for country / dial code — `[role=combobox]`, not `<select>`. Open,
  wait for `[role=option]`, and if none render, type the target to filter, then re-query.

Work authorisation answers come from the bank's intent families, so
"are you authorised to work in United Kingdom without visa sponsorship?" resolves the same
way as its US phrasing.

## Country matrix

`--region CC` selects the host and the queue:

| Region | Host | Queue |
|---|---|---|
| US | `www.indeed.com` | `queue/portal_indeed_us.jsonl` |
| GB | `uk.indeed.com` | `queue/portal_indeed_gb.jsonl` |
| CA | `ca.indeed.com` | `queue/portal_indeed_ca.jsonl` |
| IN | `in.indeed.com` | `queue/portal_indeed_in.jsonl` |
| SG | `sg.indeed.com` | `queue/portal_indeed_sg.jsonl` |
| AE | `ae.indeed.com` | `queue/portal_indeed_ae.jsonl` |

Discovery for each market comes from `apis.indeed.com/graphql` (see
`core/platforms/indeed/api.py`), which also yields real posting dates and employer URLs.

## Measured throughput and the account ceiling

- 6 submissions / 7 attempts in ~100 s on one UK queue — roughly 85% conversion once the
  two validation bugs were fixed.
- Historically the account tolerates tens per day on Indeed before challenges escalate.
  Treat >50/day as the point where the account, not the driver, is the failure mode.

Run it supervised, one region at a time, one process per region:

```bash
TARGET=15 ./scripts/ops/indeed_countries.sh
```

## Diagnostics

`scripts/tools/smartapply_doctor.py` dumps the live module when a step refuses to advance:
visible inputs with values, every button with visibility/disabled/testid, comboboxes,
iframes, labels, whether a reCAPTCHA element exists, and the `(url, percent)` tuple.

Two blind fixes with no change in the measured rate mean the model of the failure is wrong —
instrument, do not produce a third variation. That rule found both bugs above in one pass.
