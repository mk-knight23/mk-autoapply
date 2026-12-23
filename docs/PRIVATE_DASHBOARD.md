# Private application review

The dashboard adapts Dubai Command Center's daily review and company grouping to a single candidate's applications. It runs as a self-contained HTML file. It has no server, accounts, tracking, external assets or connection to the public showcase.

From the repository root, generate a demonstration with the installed project environment.

```sh
python -m scripts.tools.private_dashboard tests/fixtures/ledger_projection.json ../demo.html --evidence tests/fixtures/handler_evidence.json
```

For a private review, use the matching files from the [evidence workflow](EVIDENCE_PREVIEW.md) and a new output path in a private directory outside any repository. Omit --evidence for ledger-only use. The builder creates an owner-only file and refuses to replace an existing file. Open the output locally. It contains application details and linked event metadata, so keep the file private. Anyone with file access can view it. Do not publish it.

The summary covers the entire projected ledger. Use Companies to group openings by recorded employer name. Search filters applications and linked events by company, title or platform. Needs review shows uncertain application records and unlinked events separately. Clear search to see events that lack a company link. A match does not change the application status. The build time identifies when the page was generated, not the freshness of its inputs. Rebuild with fresh snapshots for a new review.
