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

## Saved API snapshots and private pilot imports

Use the [synthetic AUTOJOB API example](../tests/fixtures/autojob_api.json). The adapter follows the jobs and total envelope and reads jd_text. It uses the posting ID from the board URL because AUTOJOB's own ID describes a listing. Unknown timezones stay unknown. Applied or dismissed records, uncertain deadlines and inactive listings cannot be staged. The source_coverage counts apply only to the supplied page. The snapshot field flags partial pages. Use sanitized public job records only.

```sh
python -m scripts.tools.autojob_preview tests/fixtures/autojob_api.json --observed-at 2026-12-21T12:00:00Z
```

Review the printed rows, market, history and preferences. To retain a selected batch, repeat the command with `--rehearse 0 --stage pilot-a --review-id REVIEW_ID`, replacing REVIEW_ID with the printed digest. The digest binds the input and market. It does not authenticate the operator. Preferences must accept every selection. The registry and queue rehearsal remain disposable. Only the resulting public queue records persist in a private JSON batch under ~/.mk-autoapply-pilots/pilot-a. No worker consumes that directory. Use one alias per candidate. Repeating the same batch adds nothing. Overlapping employers or URLs across batches require review. To roll back, move the reported batch file outside that pilot directory while no import is running.

Optional `--ollama-model MODEL` with --rehearse requests a review-only summary of the selected description from 127.0.0.1:11434. Use a locally installed offline model and sanitized descriptions. No model is downloaded. Missing or unreachable service returns null. The response is never used for selection, answers, or submission.
