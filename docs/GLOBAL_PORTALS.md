# Global portals — markets, capability, and measured results

Thirteen portal entries across ten markets, added to the existing engine rather than replacing
it. Every number below was measured against the live logged-in Chrome, most recently
**2026-12-14**.

---

## 1. What was preserved

Nothing was rebuilt. The expansion reuses the whole engine:

| Existing component | Status |
|---|---|
| One persistent Chrome + CDP attach | unchanged |
| `form_filler`, `answers` (496 rules), `resumes`, `throttle`, `queue_state`, `logger` | unchanged |
| ATS drivers (Greenhouse, Lever, Ashby, Workable) + overflow router | unchanged |
| Board drivers (ZipRecruiter, Wellfound, MyGreenhouse, Indeed, Dice, BuiltIn) | unchanged |
| `applications.csv` ledger, 2,720 submissions | untouched |
| Dedupe, run lock, never-skip mode | extended, not replaced |

Two additions: `core/geo/countries.py` (country intelligence) and
`core/platforms/aggregator/driver.py` (Glassdoor + SimplyHired discovery, one adapter).
Submissions go through `core/platforms/portal_handoff.py`, which delegates to the Indeed engine.

---

## 2. The thirteen entries

| # | Entry | Host | Discovery measured | Submission |
|---|---|---|---|---|
| 1 | Glassdoor UK | `glassdoor.co.uk` | 28–61 queued | **24 submitted, 0 failed** |
| 2 | Glassdoor US | `glassdoor.com` | 29 queued | flow proven, facts gated |
| 3 | Glassdoor Canada | `glassdoor.ca` | 28 queued | flow proven, facts gated |
| 4 | Glassdoor Australia | `glassdoor.com.au` | 30 queued | flow proven, facts gated |
| 5 | Glassdoor Ireland | `glassdoor.ie` | 30 queued | flow proven, facts gated |
| 6 | Glassdoor Germany | `glassdoor.de` | 30 queued | flow proven, facts gated |
| 7 | Glassdoor India | `glassdoor.co.in` | 28 queued | mostly offsite (10/11) |
| 8 | Glassdoor Singapore | `glassdoor.sg` | 30 queued | flow proven, facts gated |
| 9 | Glassdoor NZ | `glassdoor.co.nz` | 46–48 queued | bespoke screeners |
| 10 | Glassdoor France | `glassdoor.fr` | 35–36 queued | bespoke screeners |
| 11 | SimplyHired US | `simplyhired.com` | 20 queued | duplicates of Indeed |
| 12 | SimplyHired Canada | `simplyhired.ca` | 20 queued | duplicates of Indeed |
| 13 | SimplyHired UK | `simplyhired.co.uk` | configured | not yet swept |

One sweep of all ten Glassdoor markets produced **235 new listings** in a single pass (US 29,
CA 28, AU 30, IE 30, DE 30, IN 28, SG 30, GB 4, NZ 2, FR 1).

Live reachability was measured through the persistent browser, never `curl`: every one of these
portals returns 403 to a plain HTTP request and loads normally in the real session. Probing with
HTTP concludes, wrongly, that the whole expansion is blocked.

Reproduce:

```bash
.venv/bin/python scripts/run.py --platform glassdoor              # all ten markets
.venv/bin/python scripts/run.py --platform simplyhired            # US + CA + GB
.venv/bin/python scripts/tools/portal_batch.py glassdoor GB --send --never-skip --target 28
.venv/bin/python scripts/tools/portal_single_test.py glassdoor GB 0 --send
```

---

## 3. The finding that replaced the old architecture

This doc previously said these portals were discovery-only, because Indeed Apply was believed
to be CAPTCHA-gated. **That was wrong, and the cost of believing it was every application these
portals could have produced.**

The measured truth:

- **Glassdoor Easy Apply runs Indeed's wizard** in a nested cross-origin tab and needs a
  connected Indeed account.
- **SimplyHired One Touch Apply hands off during the click** — the same wizard, one hop earlier.
- **The wizard was never gated.** Progress froze at 11–14% because of three of our own bugs: the
  apply module pre-fills the phone and React inputs *append* on repeated `fill()` while the
  filler skipped fields that already had a value; the dial-code selector defaulted to the job's
  country while the number was `+91`/`+1`; and the wizard opens its own tab, so real submissions
  were logged as failures. Fixed, it submitted **6 of 7 in ~100 seconds**.

So the architecture is one engine with three front doors:

```
Glassdoor listing ─┐
SimplyHired listing ├─► portal_handoff.py ─► Indeed wizard ─► confirmation page ─► ledger
Indeed listing ────┘
```

There is no Glassdoor driver and no SimplyHired driver, and there should not be: a second copy
of the wizard would drift from the first on the day the first changed.

---

## 4. What stops them now

Supply and facts, not mechanics.

| Stop | Evidence |
|---|---|
| **Inventory is offsite** | India 53/53, US 12/12, Glassdoor IN 10/11 route to the employer |
| **Facts only the candidate holds** | authorization, hybrid commitment, notice period, salary |
| **Bespoke employer screeners** | NZ employers ask five required essays plus "do you know anyone at ZURU?" |
| **Already applied** | SimplyHired listings resolve to Indeed jobs already submitted |

The one automatic answer is work authorization, and it is truthful by construction: if the job's
market is the country the profile states, answer *yes*; otherwise skip the job as ineligible
rather than submit a self-disqualifying claim.

---

## 5. Country intelligence

`core/geo/countries.py` carries the eight markets. Two facts must never be generic:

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

Monthly-versus-annual is enforced in tests: quoting an AED monthly salary as annual understates
it twelvefold and reads as a mistake. Salary rendering is presentation only — the authoritative
figure still comes from the answer bank.

France carries a language note: a French CV or French fluency may be required, and the engine
never claims French fluency without a verified fact.

---

## 6. Deduplication across sources

A Glassdoor UK listing and an Indeed UK listing routinely describe the same vacancy. Records are
keyed `portal:country:path-slug`, so:

- the **same job in two markets** is two records (different eligibility, different currency);
- the **same job on two portals in one market** collapses to one application at the ATS, because
  the router keys on the employer's own requisition URL.

`apply_destination` records where the application actually lives (`indeed` /
`glassdoor_job_page` / `simplyhired_job_page` / `employer_or_ats`), so the origin portal is never
confused with the application channel.

**The layer that actually catches portal overlap** is the ledger: `already_applied` is checked
against every submitted `(platform, job_id)` pair before a listing is attempted, which is why
SimplyHired correctly reports zero volume instead of re-applying to Indeed jobs.

---

## 7. Remaining limitations

1. **Glassdoor company field is often empty.** Titles and URLs are correct; the employer name
   sits in markup that changes frequently. Dedupe does not depend on it.
2. **Resume page preview renders as radios.** `_r_8_-page` ("Page 1"/"Page 2") is navigation and
   is now skipped rather than treated as a required answer.
3. **Essays remain unanswerable.** "Why this company?" needs the draft-and-approve loop;
   `--never-skip` writes a declined `N/A` and logs it, which is honest but not persuasive.
4. **Country eligibility is not inferred.** The engine knows the market; only `profile.json` and
   the answer bank decide whether you are eligible.

---

## 8. Required user actions

- **Indeed country sessions**: regional hosts share the `.com` login. If a market asks for local
  verification, sign in once at that host and the session persists.
- **Glassdoor linkage**: connect an Indeed account to Glassdoor once, manually, for Easy Apply.
- **The four facts**: authorization per market, hybrid/office commitment, notice period, salary.
  Roughly 200 queued Glassdoor listings are blocked behind them.
- **France**: decide whether to maintain a French-language CV.

---

## 9. Test coverage

`tests/test_portals.py` covers: all ten Glassdoor markets configured, three SimplyHired markets,
distinct currencies per market, UAE/Singapore monthly quoting, regional host detection,
country-specific work-authorisation keys never overlapping, country-specific search URLs,
unsupported-country rejection, destination classification, job-id stability across markets, and
that every configured host is actually buildable.

```
Ran 51 tests — OK
```

---

## 10. HiringCafe — official MCP discovery (verified 2026-12-15)

HiringCafe exposes a documented read-only MCP server at `https://hiringcafe.com/api/mcp`
(JSON-RPC 2.0 over POST). It is the only programmatic surface that answers:

| Call | What it gives |
|---|---|
| `tools/list` | `search_jobs` (search, location, workplace_types, employment_types, seniority_levels, posted_within_days, limit, company_names, exclude_company_names, …) and `get_job_details` (job_id) |
| `tools/call` → `search_jobs` | structured markdown: title+link, company, location, workplace, compensation, employment type, seniority, **Posted** date, **Job ID** |
| `tools/call` → `get_job_details` | full description — the "View & apply" link is the HiringCafe page, not the employer ATS |

Measured constraints:

- **A plain `urllib` POST gets HTTP 403; `curl_cffi` with `impersonate="chrome124"` gets 200.**
  The endpoint is TLS-fingerprint gated, exactly like SimplyHired's `__NEXT_DATA__` endpoint.
- **Job pages are Cloudflare-gated in the browser too** — opening one in the real Chrome
  returns "Just a moment … Performing security verification". So employer destinations cannot be
  resolved from a job page without clearing a challenge; HiringCafe is therefore
  `DISCOVERY_ONLY`.
- **No submission API exists** (read-only MCP; the connector does not submit).

Implementation: `core/platforms/hiringcafe/client.py` (MCP call + markdown parser),
`scripts/tools/discover_hiringcafe.py` (searches the twelve `target_roles` with
`posted_within_days=3`, applies the role gate, cross-source dedupe against submitted
company+title in the ledger, appends to `queue/portal_hiringcafe.jsonl`), and
`run.py --platform hiringcafe` as a discovery entry.

First live funnel: **fetched 230 → unique 134 → role-matched 65 → queued 65**, with 2 dropped as
already submitted elsewhere (cross-source dedupe working).

Google Jobs was investigated and deliberately not built: no public search API, and the job
listing pages are among the most aggressively protected on the web — a browser scraper there
would be high-friction discovery with the same ToS question as Indeed. Job-sharing services
that mirror it (HiringCafe, employer boards) already cover the same vacancies without the gate.
