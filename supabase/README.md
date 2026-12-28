# Supabase backend (prepared — not connected)

The preferred production database/storage path. Nothing here is active yet: no Supabase
credentials exist on this machine, so the deployed intake API currently uses a **private
Vercel Blob store** (same record shape, see `careers-web/server/lib/blobstore.js`).
The migration below is written against Postgres and has **not** been executed against a
live Supabase project.

## Connection steps (owner action, ~15 minutes, zero cost on Supabase Free)

1. Create a Supabase project (region close to your users; Free tier).
2. Install the CLI and link:
   ```bash
   brew install supabase/tap/supabase         # or npx supabase
   supabase login
   supabase link --project-ref <project-ref>
   ```
3. Apply the schema:
   ```bash
   supabase db push                            # runs migrations/0001_candidate_intake.sql
   ```
   This creates 11 tables (`candidate_intakes`, `candidate_profiles`, `candidate_documents`,
   `candidate_consents`, `candidate_status_history`, `candidate_operator_notes`,
   `candidate_imports`, `candidate_interviews`, `candidate_offers`, `candidate_outcomes`,
   `audit_events`), enables RLS with **no public policies**, revokes anon/authenticated
   access, and creates the **private** `candidate-documents` bucket (5 MB, PDF/DOCX only).
4. Create a storage policy allowing only `service_role` (SQL editor):
   ```sql
   create policy "service role manages candidate documents"
     on storage.objects for all to service_role
     using (bucket_id = 'candidate-documents')
     with check (bucket_id = 'candidate-documents');
   ```
5. Add Vercel environment variables (Production + Preview, **Secret**):
   - `SUPABASE_URL` — project URL
   - `SUPABASE_SERVICE_ROLE_KEY` — service role key (server-side only; never `VITE_*`)
6. Write the Supabase driver (`careers-web/server/lib/supastore.js`) implementing the same
   interface as `blobstore.js` (`createIntake`, `get`, `list`, `update`, `putOutcome`,
   `presignResume`, `presignUpload`, `verifyUpload`, `deleteIntake`, `cleanupOrphans`,
   `health`) and select it in `api/intake/index.js` + `api/operator.js` when
   `SUPABASE_URL` is set. The API contract on the wire does not change.
7. Re-run the verification suite against the new driver (`node --test server/tests/`,
   the E2E script in the Phase-2 report) before switching production traffic.

## Notes

- **Registration consent ≠ application authorization.** `candidate_consents.scope`
  distinguishes the registration consent from a future application-authorization record.
- **Résumé PII** lives only in the private bucket; `candidate_documents.storage_path` is a
  randomized path, never the candidate's filename.
- **Deletion**: `delete from public.candidate_intakes where reference = 'MK-C-…'` cascades
  rows; remove the storage object with `storage.from('candidate-documents').remove([path])`
  (the operator console's "Delete registration" action does both on the Blob backend).
- **Retention** (policy, not automatic): closed registrations 12 months
  (`select purge_closed_intakes('12 months')`), audit events 24 months, PII-free detail.
- **Free tier limits** (Supabase Free, 2026): 500 MB database, 1 GB file storage, 5 GB
  egress/month, projects pause after 7 days of inactivity — fine for a 10-candidate pilot;
  commercial use is allowed. Paid plan needed only if you exceed these.
