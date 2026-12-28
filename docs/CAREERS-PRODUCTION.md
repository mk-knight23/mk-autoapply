# Careers by Musharraf — production intake (Phase 2)

Operational reference for the public website's registration backend, operator inbox and
local candidate import. Written 2026-12-28.

## Architecture

```
candidate browser ──► https://mk-careers.vercel.app (static SPA, careers-web/)
        │  POST /api/intake            (registration)
        │  POST /api/intake {action:"upload-url"}  → PUT résumé directly to private storage
        ▼
Vercel Functions (careers-web/api/)
  intake/index.js  +  intake/health.js   → server/lib/intake-handler.js
  operator.js                            → server/lib/operator-handler.js
        │
        ▼
Private Vercel Blob store "mk-careers-intake" (BLOB_READ_WRITE_TOKEN, access: private)
  intake/v1/records/<ref>.json          registration record (no résumé bytes)
  intake/v1/resumes/<ref>/<rand>.<ext>  résumé blob (private, presigned GET only)
  intake/v1/uploads/<rand>.<ext>        direct-upload staging (validated before accepting)
  intake/v1/idx/submission/<sha>.json   idempotency marker (atomic allowOverwrite:false)
  intake/v1/idx/email/<sha>.json        duplicate-email marker
  intake/v1/outcomes/<ref>.json         operator outcome tracker

Operator browser ──► /ops (careers-web) ──► /api/operator (HttpOnly session cookie)
Operator machine ──► scripts/ops/intake_remote.py ──► /api/operator (Bearer token)
                       └─► candidates.py import-intake <record.json>  (local workspace)
```

Preferred alternative (prepared, not connected): Supabase Postgres + private Storage —
schema in `supabase/migrations/0001_candidate_intake.sql`, steps in `supabase/README.md`.
No Supabase credentials exist yet, so the live backend is the Blob store above.

## Environment variables (Vercel project `mk-careers`, all environments)

| Name | Type | Purpose |
|---|---|---|
| `BLOB_READ_WRITE_TOKEN` | auto (store link) | private store access — created with the `mk-careers-intake` store |
| `CAREERS_OPERATOR_TOKEN` | Secret | shared operator token for `/ops` login + Bearer API; stored locally at `~/.mk-careers/operator-token.txt` (0600) |
| `CAREERS_SUPPORT_EMAIL` | Secret (config) | support address shown in the confirmation email (default `musharraf@mkazi.live`, verified deliverable) |
| `RESEND_API_KEY` / `EMAIL_FROM` | *not set* | enable the confirmation email via Resend; without them `email_confirmation.status = "pending"` and the inbox shows it |
| `CAREERS_SITE_URL` | optional | base URL used in the email footer (default `https://mk-careers.vercel.app`) |

Frontend build vars: `VITE_SUPPORT_EMAIL` (default `musharraf@mkazi.live`), `VITE_SITE_URL`.

## API

### `GET /api/intake/health` (also `/api/intake`)
`200 {"ok":true,"service":"mk-careers-intake","version":"1.0.0","storage":"ready","storage_kind":"blob","direct_upload":true,"email":"pending"}`
`503 {"ok":false,...}` when storage is not reachable/configured. The website hides its
"preview" notice only while this returns 200.

### `POST /api/intake`
Body: `submission_id, full_name, email, phone, city, country, employment_status,
years_experience, current_role, desired_roles, work_arrangement, linkedin, github,
portfolio, consent, consent_version, resume { filename, content_type, size, base64 | pathname }`.

| Case | Status | Body |
|---|---|---|
| stored | 201 | `{ok:true, reference:"MK-C-XXXXXX", email:{status}}` |
| validation | 400 | `{ok:false, fields:{...}}` |
| duplicate submission id | 409 | `{ok:false, duplicate:true, reference:<original>}` |
| duplicate email | 409 | `{ok:false, duplicate:true, reference:<original>}` |
| résumé > 5 MB (upload-url) | 413 | clear message |
| rate limit (20/h per IP per instance) | 429 | retry later |
| storage failure | 503 | "Nothing was sent — please try again" (never a false success) |

### `POST /api/intake {action:"upload-url", filename, size}`
Returns `{ok, pathname:"intake/v1/uploads/<32hex>.<ext>", upload_url, expires_at (10 min),
content_type, max_bytes}` — a presigned PUT to private storage (needed because Vercel
Functions cap request bodies at ~4.5 MB, below a 5 MB base64 résumé). The browser PUTs the
file with progress, then posts the metadata form with `resume.pathname`; the server
re-verifies size, content type and file magic bytes before accepting the registration.
Inline base64 remains supported for résumés ≤ 2.5 MB.

### `operator API (/api/operator)`
Auth: `POST {action:"session", token}` sets `mk_ops=<exp>.<hmac>; HttpOnly; Secure;
SameSite=Strict; Path=/; Max-Age=43200`, or `Authorization: Bearer <CAREERS_OPERATOR_TOKEN>`.
Tokens are never read from the URL.

- `GET ?action=session|list[&status=]|item&reference=|resume&reference=|outcome&reference=`
  - `resume` → 302 to a 60-second presigned private URL (no credential in the URL)
- `POST {action: status|note|outcome|imported|cleanup|delete|logout}`

Statuses: `new, under_review, shortlisted, waitlist, missing_info,
authorization_pending, ready_for_import, imported, closed`.

## Consistency and reliability notes

- **Read-after-write**: JSON blobs are read with `useCache:false` and written with
  `cacheControlMaxAge:0`; `update()` uses ETag `ifMatch` with retry, so two operator actions
  can never silently revert each other (observed and fixed during Phase 2).
- **Idempotency**: `submission_id` and normalised email are claimed with
  `allowOverwrite:false` markers before the record is written; a failed write releases the
  markers so the candidate can retry with the same payload.
- **Private résumés**: store is `access: private`; the only read paths are the operator
  endpoints (session required) and the 60-second presigned URL it redirects to. The public
  API never returns records or object paths.
- **Rate limit** is per warm instance in memory (suited to pilot volume); the Supabase path
  adds a DB-backed limiter.
- **Correlation ids**: every response carries `x-request-id`; stdout logs are structured,
  privacy-safe (no names/emails/file contents), and prefixed `mk-careers-intake` /
  `mk-careers-operator`.

## Operator workflow

1. Candidate registers at `/apply` → sees confirmation screen with reference `MK-C-XXXXXX`.
2. Operator opens `/ops` → signs in with the operator token (cookie session, 12 h).
3. Review tabs → open a registration → read details, open résumé (short-lived link).
4. Set status (`shortlisted`, `missing_info`, `ready_for_import` …), add notes, record outcomes.
5. Fetch + import locally (outbound HTTPS from the Mac; no inbound port or tunnel):
   ```bash
   .venv/bin/python scripts/ops/intake_remote.py list
   .venv/bin/python scripts/ops/intake_remote.py fetch MK-C-XXXXXX   # → ~/.mk-careers/intake-fetch/<ref>/{record.json,resume.pdf}
   .venv/bin/python scripts/ops/candidates.py --data-dir ~/mk-autoapply-data import-intake ~/.mk-careers/intake-fetch/MK-C-XXXXXX/record.json
   .venv/bin/python scripts/ops/intake_remote.py mark MK-C-XXXXXX --candidate MK-0004
   ```
   Import always yields `authorization_status=pending`, `liveApplyAllowed=false`,
   `schedule.enabled=false`, `mode=dry_run`; registration consent never authorizes
   applications. Re-running the import returns the same workspace (idempotent on `intakeRef`).
6. Deletion request: "Delete registration & résumé" in `/ops` (removes record, résumé blob,
   outcome object, and releases the email marker).

## Data retention / deletion

- Records and résumés persist until deleted by the operator; deletion is immediate and
  complete for the Blob backend (record + résumé + outcome + email marker). Released email
  markers allow a future re-registration.
- Orphan uploads (direct uploads never attached to a registration) are removed by
  `POST /api/operator {action:"cleanup"}` after 24 h.
- Logs: Vercel function logs contain reference ids and statuses only, no PII.

## Costs and plan caveats

- Vercel **Hobby** (current): static + functions + 1 private Blob store included — $0
  incremental. Blob Hobby allowance: 1 GB storage, 10 GB data transfer, 10k advanced ops
  (pilot volume is a few MB). **Hobby is for non-commercial projects** under Vercel's Fair
  Use Policy — before charging candidates, move the project to Pro ($20/user/month) or
  self-host the same functions; this is an owner decision, nothing was upgraded.
- Supabase Free (if adopted): 500 MB DB, 1 GB storage, 5 GB egress/month.
- Resend (if adopted): free tier 100 emails/day, 3,000/month. Confirmation email currently
  `pending` (not configured).

## Custom domain (not changed)

`mkazi.live` is in the Vercel team but its nameservers are third-party (Google Cloud DNS),
so the Vercel DNS wildcard record does not affect public resolution — `careers.mkazi.live`
does not resolve today. To connect (owner approval required):

1. `vercel domains add careers.mkazi.live mk-careers` (team `mkknights-projects`).
2. At the DNS provider for `mkazi.live`: add `CNAME careers → cname.vercel-dns.com`
   (or `A careers → 76.76.21.21`).
3. Wait for DNS propagation; Vercel issues TLS automatically.

`https://mk-careers.vercel.app` remains the working production URL until then.

## Known limits / next steps

- Confirmation email needs `RESEND_API_KEY` + `EMAIL_FROM` (or another provider) — code is
  in `server/lib/email.js`, idempotent once per registration, never attaches the résumé.
- Candidate account area (auth, per-candidate dashboard) is not built; `/candidate-preview`
  stays sample-data only.
- Supabase adapter not written (schema + RLS + policies prepared).
- No automated browser-job retries for the operator console login; sessions expire after 12 h.
