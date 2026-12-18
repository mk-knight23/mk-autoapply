# Direct Career Apply

**Apply on the employer's own application page first.** When a job is discovered on a
portal and the listing points to an external application (Indeed "Apply on company site",
Wellfound/ZipRecruiter offsite links harvested into `queue/ats_overflow.jsonl`), the engine
now resolves that external target, detects the employer's ATS, and applies there through the
matching ATS driver — instead of skipping the job as `unavailable_offsite_ats`.

## Pipeline

```
Discover job (portal)
  -> extract job dict {title, company, external_url, listing_url, source, job_id}
  -> company guard (one company = one application, cross-process claim)
  -> resolve career target        core/direct/resolver.py
       A external_url / offsite_url / apply_url from the listing
       B explicit career_url in the listing
       C verified company cache (logs/career_cache.json)
       D career-page candidates on a known company domain (probed, cached)
       E portal listing fallback
  -> detect ATS                   core/direct/ats.py   (18 vendors + custom)
  -> exact-match check            core/direct/matching.py (EXACT/VERIFIED/AMBIGUOUS/NOT_FOUND/EXPIRED)
  -> apply via driver:
       greenhouse / lever / ashby / workable   existing drivers, unchanged
       custom employer form (unknown ATS)      core/direct/generic.py (shared form_filler + submit detection)
       other known ATS vendors (Workday, iCIMS, ...) -> skipped `unsupported_ats_<name>` (honest, not faked)
  -> record ledger row + vocab status (core/direct/statuses.py)
```

## Where it is wired in

- `core/platforms/indeed/driver.py` — offsite jobs (no "Apply with Indeed" button) now open
  the employer link in a tab and call `core.direct.engine.apply_direct_job`. If the target is
  unsupported or missing, the old behaviour stays (`skipped: unavailable_offsite_ats` +
  overflow record).
- `core/platforms/ats/overflow.py` — `classify_ats` delegates to the central detector
  (legacy names preserved) and unknown `other` targets try the generic direct handler.
- `core/common/company_guard.py` still enforces **one company = one application** for every
  direct application (claim taken in the portal loop before the direct attempt).

## Matching outcomes

| Outcome | Meaning | Proceeds? |
|---|---|---|
| `EXACT_MATCH` | requisition/job id in the career URL matches | yes |
| `VERIFIED_MATCH` | normalised titles equivalent (AI≈Artificial Intelligence, GenAI≈Generative AI, Full-Stack order-insensitive) and location compatible | yes |
| `AMBIGUOUS_MATCH` | similar title, not equivalent | no |
| `NOT_FOUND` | nothing matches | no |
| `EXPIRED` | listing says closed / no longer accepting | no |

## Status vocabulary

`core/direct/statuses.py` carries the richer vocabulary (`APPLIED_DIRECT`, `APPLIED_PORTAL`,
`NEEDS_REVIEW`, `SUBMISSION_UNCERTAIN`, `EXPIRED`, `BLOCKED`, `FAILED`, `ALREADY_APPLIED`,
plus pipeline stages). The ledger keeps its stable status column; `to_ledger_status` maps
vocab → ledger (`submitted`, `needs_review`, `submission_unknown`, `skipped`, `blocked`,
`failed`).

## Configuration

YAML (`config.yaml` → `direct_career:`) or env vars with the same names in UPPER_SNAKE_CASE:

| Key | Default | Purpose |
|---|---|---|
| `direct_career_apply` | true | master switch for the direct path |
| `prefer_direct_application` | true | try employer page before portal submission |
| `allow_portal_fallback` | true | use the portal listing when no career page is found |
| `enable_career_discovery` | true | probe known company domains for career pages |
| `enable_ats_detection` | true | central ATS detection |
| `enable_cross_platform_dedup` | true | company guard + requisition dedupe |
| `enable_career_cache` | true | `logs/career_cache.json` memo of verified career pages |
| `career_search_timeout` | 30 | seconds per career-page probe |
| `require_verified_job_match` | true | only exact/verified matches auto-apply |
| `allow_generic_form_handler` | true | generic handler for custom career forms |
| `verify_submission` | true | confirmation text check before marking submitted |

## Tests

`tests/test_direct_career.py` — ATS detection (all vendors + HTML embeds), title synonym
equivalence, requisition-id extraction, match outcomes incl. expiry, career URL candidates,
domain verification, resolver priority (external → cache → domain probe → portal fallback),
engine dispatch (supported driver / generic handler / unsupported ATS / no target), config
env precedence, status mapping.

## Genuine limitations

- Only Greenhouse, Lever, Ashby and Workable have full drivers. Workday, SmartRecruiters,
  iCIMS, BambooHR, Jobvite, Teamtailor, Recruitee, Breezy, JazzHR, Personio, SuccessFactors
  and Oracle are **detected** but return `unsupported_ats_<name>` — they are not faked.
- Custom career forms use the generic handler (shared form filler + confirmation detection);
  multi-step custom forms with non-standard widgets fall back to `needs_review`.
- Company-domain discovery only runs when a domain is known (`company_domain`); domain
  ownership is never assumed from a company name alone (verified by host match/ATS embed).
- No CAPTCHA/login bypass: blocked pages skip and continue with the next job.
