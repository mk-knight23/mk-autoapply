# AUTOJOB offline import rehearsal

Run these commands from the repository root with the project environment active.

```sh
python -m scripts.tools.autojob_preview tests/fixtures/autojob_preview.json
python -m scripts.tools.autojob_preview tests/fixtures/autojob_preview.json --market remote
python -m scripts.tools.autojob_preview tests/fixtures/autojob_preview.json --rehearse 0 1
```

The first command reports two eligible listings, one non-AI role and one manual review. The second restricts the selection to explicit remote listings. The third sends two selected zero-based row indexes through the existing shared discovery catalog and distribution functions twice, inside a temporary registry. The synthetic candidate has live application disabled. The second pass must add zero queue and overflow records. The temporary directory is removed on exit. No production import option exists.

## Input and decisions

Use the [sanitized example](../tests/fixtures/autojob_preview.json). Supply observed_at with timezone and a jobs array of flat records containing id, company, title and url. Optional fields include description, country, location, remote (boolean), domain, status, expired, closed and isListed. Use an explicit country code or name for uae, uk and usa. The default market is all. A missing country does not qualify for a country filter. Observed time is discovery time, never a publication date.

The standalone AI rule follows AUTOJOB's title or description test. AI/ML and AI-powered match. Paid, Email and OpenAI alone do not. The report names the matching field and omits description text. Use only sanitized inputs as output includes public URLs and titles.

The adapter recognizes Greenhouse, Lever and Ashby board hosts. Other hosts, conflicting identities, existing AUTOJOB queue activity and unknown statuses require manual review. The [guard comparison](DISCOVERY_PREVIEW.md) accepts an optional catalog and one synthetic candidate's history array here. Review route_counts for the final filter results, as counts only describes catalog identity. The rehearsal rejects repeated selections, multiple openings for the same company and any ineligible selection. Optional preferences use the main discovery schema, for example `{"remote_only":true}`, and are applied during distribution.

No AUTOJOB database, live account, production queue or scheduler is connected. Before considering persistent imports, verify source records against a sanitized export and review skipped, ambiguous and duplicate outcomes. The rehearsal cannot confirm live job availability or permission to apply.
