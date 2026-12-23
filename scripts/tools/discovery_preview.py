"""Compare saved ATS board listings with a synthetic catalog, without a worker."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from core.candidates.discovery_store import compute_shared_job_key, normalize_public_job_url

FIELDS = {
    "greenhouse": ("title", ("absolute_url",), "first_published"),
    "lever": ("text", ("hostedUrl", "applyUrl"), "createdAt"),
    "ashby": ("title", ("applyUrl", "jobUrl"), "publishedAt"),
}


def timestamp(value: object, *, milliseconds: bool = False) -> datetime | None:
    try:
        if milliseconds:
            # Reject seconds, booleans and non-finite values instead of inventing dates.
            if isinstance(value, (str, int, float)) and 1e12 <= float(value) < 1e13:
                return datetime.fromtimestamp(float(value) / 1000, UTC)
        elif isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo:
                return parsed.astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def listing(entry: object, observed: datetime) -> dict:
    if not isinstance(entry, dict):
        raise ValueError("invalid_entry")
    source = text(entry.get("source"))
    company = text(entry.get("company"))
    raw = entry.get("posting")
    if source not in FIELDS or not company or not isinstance(raw, dict):
        raise ValueError("invalid_board")
    title_field, urls, date_field = FIELDS[source]
    title = text(raw.get(title_field))
    url = next((text(raw.get(k)) for k in urls if text(raw.get(k))), "")
    identifier = raw.get("id")
    req = str(identifier) if type(identifier) is int else text(identifier)
    if not title or not req:
        raise ValueError("missing_title_or_id")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None:
        raise ValueError("invalid_url")
    job = dict(
        employer=company,
        employer_domain=text(entry.get("domain")),
        title=title,
        requisition_id=req,
        url=normalize_public_job_url(url),
    )
    posted = timestamp(raw.get(date_field), milliseconds=source == "lever")
    if posted and posted > observed:
        posted = None
    return dict(
        **job,
        source=source,
        job_key=compute_shared_job_key(job),
        posted_at=posted.isoformat() if posted else None,
        age_days=(observed - posted).days if posted else None,
    )


def preview(data: dict) -> dict:
    observed = timestamp(data.get("observed_at"))
    entries = data.get("listings")
    existing = data.get("catalog", [])
    if not observed or not isinstance(entries, list) or not isinstance(existing, list):
        raise ValueError("Expected timezone-aware observed_at, listings and optional catalog arrays")
    known = set()
    for job in existing:
        if not isinstance(job, dict) or not any(text(job.get(k)) for k in ("job_key", "url", "career_url")):
            raise ValueError("Catalog rows need a job key or URL")
        known.add(text(job.get("job_key")) or compute_shared_job_key(job))
    seen: dict[str, int] = {}
    rows: list[dict] = []
    for index, entry in enumerate(entries):
        try:
            row = listing(entry, observed)
        except ValueError as exc:
            rows.append(dict(index=index, decision="invalid", reason=str(exc)))
            continue
        key = row["job_key"]
        if key in known:
            row.update(decision="duplicate", reason="existing_catalog")
        elif key in seen:
            row.update(decision="duplicate", reason="same_batch", first_index=seen[key])
        else:
            seen[key] = index
            row.update(decision="new", reason="unseen_key")
        rows.append(dict(index=index, **row))
    return dict(observed_at=observed.isoformat(), counts=dict(Counter(r["decision"] for r in rows)), rows=rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.fixture.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        print(json.dumps(preview(data), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
