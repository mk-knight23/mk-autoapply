# Offline discovery preview

Run from the repository root with the project's Python environment.

```sh
python -m scripts.tools.discovery_preview tests/fixtures/discovery_preview.json
```

The sample prints two new catalog keys and two duplicates. The command reads one JSON file and prints JSON to stdout. It has no live mode, scheduler, profile access, ledger import or queue writer. Use synthetic or sanitized public listings. The output includes URLs, so remove tokens before use.

## Input

Use [the fixture](../tests/fixtures/discovery_preview.json) as a template. Supply a timezone-aware observed_at timestamp and a listings array. Each item contains source, company, optional employer domain in domain, and the raw posting object with its id. The optional catalog accepts existing shared job records with a job_key or URL.

| Source | Title | Preferred URL and fallback | Date |
|---|---|---|---|
| greenhouse | title | absolute_url | first_published |
| lever | text | hostedUrl or applyUrl | createdAt in epoch milliseconds |
| ashby | title | applyUrl or jobUrl | publishedAt |

The date fields follow [V4's board adapters](https://github.com/mk-knight23/mk-autoapply-v4/blob/46689082/src/core/discovery/atsBoards.ts). Age is the number of whole days before observed_at. Missing, invalid, timezone-free ISO or future timestamps remain unknown. Updated dates never substitute for publication dates.

## Interpretation

Rows retain input order and zero-based indexes. Existing catalog keys take precedence over repeats within the batch. Each same_batch duplicate references the first occurrence. Invalid entries retain a reason. The main discovery key uses employer domain plus requisition when both exist, otherwise the normalized URL. Supply the same domain convention on both sides. IDs from different providers can collide within a domain, so inspect matches before any future import.

A new key only means unseen in this comparison. Live availability, eligibility, company limits, candidate history and ambiguous submissions still require the existing checks. This command cannot authorize applications. To stop using it, omit the command. No data migration or rollback is needed.

## Guard and recovery comparison

Add an optional histories object keyed by synthetic candidate alias. Each value is a list of ledger rows with status and either company or url. Optional fields are title, platform, job_id and reason. For example, use `"histories":{"first":[{"company":"Example","status":"CONFIRMATION_CHECK"}],"second":[]}`.

The preview writes separate disposable CSV fixtures in a temporary directory for each alias. It compares the existing company and requisition guard with a conservative translation of V4 states. Pending confirmation, uncertain submission and active claims require reconciliation or a hold. No item is retried. A pre-submit interruption still needs the standard checks. The recovery array follows history order. A blank guard reason means that guard found no match.

The report excludes known closed or unlisted records and flags conflicting provider IDs and inconsistent URL keys for manual review. Only new rows reach the candidate comparison. An unblocked result is not permission to apply. No live claims, preferences or actual job availability are queried.
