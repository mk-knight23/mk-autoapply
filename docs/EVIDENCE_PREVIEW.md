# Phase 3 evidence preview

Run this synthetic comparison from the repository root.

```sh
python -m scripts.tools.evidence_preview tests/fixtures/ledger_projection.json tests/fixtures/handler_evidence.json
```

The example shows one matching confirmation and one assessment held for low confidence. The companion export command is available on Gmail Handler's codex/evidence-export branch. No inbox access, database connection, shared credentials, scheduling or ledger writes are involved. Keep real exports disabled pending review of the producer and validation on labeled samples.

## Contract

Use a separate projection and evidence file per candidate. The projection has an opaque 32-character lowercase hexadecimal candidate alias and an applications array. Supply the original string values of timestamp, platform, job_id, title, company, url and status. Their order and exact contents define the reference using [Gmail Handler's row hash](https://github.com/mk-knight23/mk-gmail-handler/blob/97883658/src/gmail_handler/matching.py). A status change changes the reference. Regenerate stale projections instead of guessing a match. These identifiers are for joining records, not proof of origin.

The evidence.v1 object contains schema and events. Each event has exactly event_id, candidate, row_hash, kind, occurred_at and confidence. Use stable 32-character lowercase hex IDs, a timezone-aware timestamp and numeric confidence from zero to one. Allowed kinds are confirmation, recruiter_reply, assessment, interview, rejection and offer. No sender, subject, body, attachments or access tokens belong in an export.

The reader rejects extra fields, mismatched candidates and conflicting event IDs. Identical repeats collapse within each snapshot. Only a unique submitted row at confidence 0.90 or above receives a link. This provisional threshold needs calibration. Missing references, repeated ledger rows, low-confidence events and uncertain submissions stay unlinked. The preview never upgrades submission evidence. Treat stdout as private and keep it out of the public site.

## Private snapshot workflow

From AutoApply, run `python -m scripts.tools.evidence_scope candidate.csv /private/new-run` against one candidate's ledger copy. Use a new directory outside both repos. Keep projection.json private. Reuse the printed alias with --candidate for subsequent snapshots. Each alias must represent only one candidate. The scope is deliberately limited to submitted and uncertain application rows. Duplicate or ambiguous keys abort preparation.

In the installed Handler checkout, run `python -m gmail_handler.evidence_export snapshot.sqlite /private/new-run/scope.json /private/new-run/evidence.json` using a standalone SQLite backup for that candidate. Only the scope is required from AutoApply. Return to AutoApply and run `python -m scripts.tools.evidence_preview /private/new-run/projection.json /private/new-run/evidence.json`. Each review uses a full snapshot. Do not combine multiple snapshots. The adapter assumes the same candidate and consistent ledger dates in both backups. Confirm any held items in the source system. Removing the private run folder retires the snapshot without modifying either source.
