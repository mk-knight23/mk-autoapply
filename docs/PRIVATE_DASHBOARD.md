# Private application review

The dashboard adapts Dubai Command Center's daily review and company grouping to a single candidate's applications. It runs as a self-contained HTML file. It has no server, accounts, tracking, external assets or connection to the public showcase.

From the repository root, generate a demonstration with the installed project environment.

```sh
python -m scripts.tools.private_dashboard tests/fixtures/ledger_projection.json ../demo.html --evidence tests/fixtures/handler_evidence.json
```

For a private review, use the matching files from the [evidence workflow](EVIDENCE_PREVIEW.md) and a new output path in a private directory outside any repository. Omit --evidence for ledger-only use. The builder creates an owner-only file and refuses to replace an existing file. Open the output locally. It contains application details and linked event metadata, so keep the file private. Anyone with file access can view it. Do not publish it.

The summary covers the entire projected ledger. Use Companies to group openings by recorded employer name. Search filters applications and linked events by company, title or platform. Needs review shows uncertain application records and unlinked events separately. Clear search to see events that lack a company link. A match does not change the application status. The build time identifies when the page was generated, not the freshness of its inputs. Rebuild with fresh snapshots for a new review.

## Company details, tasks and documents

Use --workspace with a candidate-specific file like [the example](../tests/fixtures/dashboard_workspace.json). Use the same candidate alias as the projection and application references from scope.json. Unknown references fail the build. Company details show roles, linked events, tasks and documents for the recorded employer name.

In Tasks, add or edit a title, due date and optional application. Complete, reopen or remove items there. Changes live in the current tab. Download a task snapshot before closing, keep the download private and use --tasks with that JSON for the next build. It replaces the workspace task list. A different candidate scope is rejected. Reconcile changed ledger references before rebuilding.

Documents accepts explicitly supplied résumé and cover-letter text only. The text becomes part of the HTML. No document search on disk or generation is performed. Use reviewed excerpts and keep the file on an access-controlled device.

## Discovery

Use --discovery with JSON stdout from scripts.tools.autojob_preview. Only source_coverage totals are embedded. The totals describe the imported page, before individual candidate preferences and selection. Missing evidence, workspace or discovery inputs leave the other views available. These options never modify an application or a queue.

## Remote research

Pass --remote with the path to Global Remote Work Intelligence's data/exports directory. The importer reads platforms.csv, claims.csv and pricing.csv. It was checked against [snapshot 05554b2c](https://github.com/mk-knight23/global-remote-work-intelligence/tree/05554b2c/data/exports). The HTML embeds the platform summaries, geographic claims and candidate-only price observations. It does not embed the entire research repository or fetch pages. Keep the snapshot private.

Select Remote research, filter by platform or category and choose View evidence. Expand a source date to inspect its URL. The view uses claim retrieval dates and pricing observation dates. The 90-day review label is a dashboard reminder measured at build time. It does not establish the validity of a price. Missing prices mean unknown cost, and geographic claims describe the platform, never a candidate's eligibility for a specific listing. The adapter does not create application drivers, modify preferences or enqueue jobs.

Use Compare on two or more sources to compare candidate prices, geography, evidence dates and conflict flags. Place the research repository's research/claim-conflicts.json next to the CSV files to include unresolved discrepancies. Missing conflict data does not prove agreement.

Optionally provide listing-regions.json in that directory with a candidate location and explicit per-posting restrictions extracted from the listing. Example structure follows.

```json
{"country":"IN","jobs":[{"platform_id":"remote-ok","title":"Example AI Engineer","allowed":["IN"],"excluded":[],"worldwide":false,"source_url":"https://example.org/job","checked_at":"2026-12-23"}]}
```

Use two-letter uppercase country codes. Unknown, conflicting or over-30-day-old rules require review. A geographic match does not establish work authorization. This view cannot submit an application.
