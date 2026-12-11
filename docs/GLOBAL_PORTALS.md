# Global portal expansion — capability matrix and delivery report

Nine regional portal entries across eight markets, added to the existing engine rather than
replacing it. Every number below was measured on 2026-12-11 against the live logged-in Chrome.

---

## 1. What was preserved

Nothing was rebuilt. The audit found a working engine and the expansion reuses all of it:

| Existing component | Status |
|---|---|
| One persistent Chrome + CDP attach | unchanged |
| `form_filler`, `answers` (400 rules), `resumes`, `throttle`, `queue_state`, `logger` | unchanged |
| ATS drivers (Greenhouse, Lever, Ashby, Workable) + overflow router | unchanged |
| Board drivers (ZipRecruiter, Wellfound, MyGreenhouse, Indeed, Dice, BuiltIn) | unchanged |
| `applications.csv` ledger, 2,201 submissions | untouched |
| Dedupe, run lock, never-skip mode | extended, not replaced |

Two additions: `core/geo/countries.py` (country intelligence) and
`core/platforms/aggregator/driver.py` (Glassdoor + SimplyHired, one engine).

---

## 2. The nine entries

| # | Entry | Host | Researched | Adapter | Discovery tested | Submission |
|---|---|---|---|---|---|---|
| 1 | Glassdoor UK | `glassdoor.co.uk` | yes | yes | **29 jobs** | discovery only |
| 2 | Glassdoor NZ | `glassdoor.co.nz` | yes | yes | **30 jobs** | discovery only |
| 3 | Glassdoor FR | `glassdoor.fr` | yes | yes | **30 jobs** | discovery only |
| 4 | Indeed India | `in.indeed.com` | yes | existing driver | **16 cards / 600 jobs** | assisted (reCAPTCHA) |
| 5 | Indeed UAE | `ae.indeed.com` | yes | existing driver | **16 cards** | assisted |
| 6 | Indeed Singapore | `sg.indeed.com` | yes | existing driver | **16 cards / 50+** | assisted |
| 7 | Indeed UK | `uk.indeed.com` | yes | existing driver | **16 cards**, dry-run verified | assisted |
| 8 | SimplyHired Canada | `simplyhired.ca` | yes | yes | **20 jobs** | discovery only |
| 9 | SimplyHired US | `simplyhired.com` | yes | yes | **20 jobs** | discovery only |

Live reachability was measured through the persistent browser, not `curl`: **all nine return
HTTP 403 to a plain request** and all nine load normally in the real session. Probing them with
HTTP would have concluded, wrongly, that every portal was blocked.

Reproduce:

```bash
.venv/bin/python scripts/tools/portal_probe.py --all      # reachability, login, link hosts
.venv/bin/python scripts/run.py --platform glassdoor      # GB + NZ + FR discovery
.venv/bin/python scripts/run.py --platform simplyhired    # CA + US discovery
.venv/bin/python scripts/run.py --platform indeed --region GB --max 2
```

---

## 3. Why these are discovery sources, not submission engines

This is the central finding, and it is not a limitation I chose:

- **Glassdoor Easy Apply requires a connected Indeed account**, and non-Easy-Apply listings
  redirect to the employer. Automating it means automating Indeed Apply.
- **SimplyHired One Touch Apply routes through Indeed** — the probe already shows
  `ca.indeed.com` links on the Canadian portal.
- **Indeed's terms (29 Sept 2026)** prohibit automation of the Indeed Apply process outside
  their own tooling, and their own "Apply For Me" lost its unattended mode on 4 Aug 2026.
- **Indeed SmartApply is reCAPTCHA-gated** between steps (verified 2026-12-10: Continue
  re-renders, progress stays at 14%, `g-recaptcha-response` empty, no validation error).

So the honest architecture is the one the research supports:
**nine discovery entries → one normalised, deduplicated queue → the employer's own ATS.**

That is also the better business outcome: the employer form responds at roughly **31%** against
**14%** for the job board.

What the engine does on Indeed today: full discovery, form pre-fill, and a co-pilot
(`scripts/tools/indeed_assist.py`) that fills each step as a human clicks the transition.

---

## 4. Country intelligence

`core/geo/countries.py` carries the eight markets. The two facts that must never be generic:

| Market | Currency | Salary period | Work-authorisation phrasing |
|---|---|---|---|
| India | INR | annual | eligible to work in India |
| UAE | AED | **monthly** | UAE work visa, Emirates ID |
| Singapore | SGD | **monthly** | Employment Pass, S Pass |
| UK | GBP | annual | right to work in the UK, sponsorship licence |
| Canada | CAD | annual | Canadian work permit, LMIA |
| USA | USD | annual | work authorization, sponsorship |
| New Zealand | NZD | annual | accredited employer work visa |
| France | EUR | annual | autorisation de travail, titre de séjour |

Monthly-versus-annual is enforced in tests, because quoting an AED monthly salary as annual
understates it twelvefold and looks like a mistake to a recruiter. Salary rendering is a
presentation helper only — the authoritative figure still comes from the answer bank.

France carries a language note: a French CV or French fluency may be required, and the engine
must never claim French fluency without a verified fact.

---

## 5. Deduplication across sources

A Glassdoor UK listing and an Indeed UK listing routinely describe the same vacancy. Records are
keyed `portal:country:path-slug`, so:

- the **same job in two markets** is two records (different eligibility, different currency);
- the **same job on two portals in one market** collapses to one application when it reaches the
  ATS, because the ATS router keys on the employer's own requisition URL.

`apply_destination` records where the application actually lives
(`indeed` / `glassdoor_job_page` / `simplyhired_job_page` / `employer_or_ats`), so the origin
portal is never confused with the application channel.

---

## 6. Remaining limitations

1. **Glassdoor company field is often empty.** Titles and URLs are correct; the employer name
   sits in markup that changes frequently. Dedupe does not depend on it.
2. **Glassdoor quick-apply is not attempted.** See §3.
3. **Indeed regional runs are discovery + assisted**, identical to the US case.
4. **Essays remain unanswerable.** "Why this company?" still needs the tier-4 draft-and-approve
   loop; no portal expansion changes that.
5. **Country eligibility is not inferred.** The engine knows the market; only `profile.json` and
   the answer bank decide whether you are eligible.

---

## 7. Required user actions

- **Indeed country sessions**: the four regional Indeed portals share the `.com` login. If a
  market asks for local verification, sign in once at that market's host and the session persists.
- **Glassdoor account linkage**: if you want Easy Apply availability recorded (not automated),
  connect an Indeed account to Glassdoor once, manually.
- **France**: decide whether to maintain a French-language CV. The engine will not claim French
  fluency regardless.

---

## 8. Test coverage

`tests/test_portals.py` adds 12 tests: all eight markets configured with distinct currencies,
UAE/Singapore monthly quoting, regional host detection, country-specific work-authorisation
keys never overlapping, country-specific search URLs, unsupported-country rejection, destination
classification, and job-id stability across markets.

```
Ran 41 tests — OK
```
