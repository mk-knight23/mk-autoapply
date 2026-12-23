"""Validate an offline evidence export against a candidate's ledger projection."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from scripts.tools.discovery_preview import timestamp

FIELDS = ("timestamp", "platform", "job_id", "title", "company", "url", "status")
EVENT = {"event_id", "candidate", "row_hash", "kind", "occurred_at", "confidence"}
KINDS = {"confirmation", "recruiter_reply", "assessment", "interview", "rejection", "offer"}
LEGACY_APPLIED_STATUSES = frozenset({"applied"})
UNCONFIRMED_SUBMISSION_STATUSES = frozenset({"submission_unknown", "unknown_result_after_submit", "needs_review"})
OPAQUE = re.compile(r"[0-9a-f]{32}")


def row_hash(row: dict) -> str:
    """Match MK Gmail Handler matching._row_hash, including status and field order."""
    if set(row) != set(FIELDS) or not all(isinstance(row[k], str) for k in FIELDS):
        raise ValueError("Expected only the seven ledger projection fields")
    if (
        any("|" in row[k] for k in FIELDS)
        or not row["timestamp"]
        or not row["platform"]
        or not (row["job_id"] or row["url"])
    ):
        raise ValueError("Incomplete or ambiguous application reference")
    key = "|".join(row[k] for k in FIELDS)
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:32]


def reconcile(ledger: dict, export: dict) -> dict:
    if (
        not isinstance(ledger, dict)
        or set(ledger) != {"candidate", "applications"}
        or not isinstance(ledger["applications"], list)
    ):
        raise ValueError("Expected a candidate ledger projection")
    candidate = ledger["candidate"]
    if not isinstance(candidate, str) or not OPAQUE.fullmatch(candidate):
        raise ValueError("Expected an opaque candidate reference")
    if (
        not isinstance(export, dict)
        or set(export) != {"schema", "events"}
        or export["schema"] != "evidence.v1"
        or not isinstance(export["events"], list)
    ):
        raise ValueError("Unsupported evidence export")
    statuses: dict[str, list[str]] = {}
    for row in ledger["applications"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid ledger row")
        statuses.setdefault(row_hash(row), []).append(row["status"])
    seen: dict[str, dict] = {}
    timeline = []
    for event in export["events"]:
        if not isinstance(event, dict) or set(event) != EVENT:
            raise ValueError("Invalid evidence fields")
        if event["candidate"] != candidate:
            raise ValueError("Candidate mismatch")
        if not all(isinstance(event[k], str) and OPAQUE.fullmatch(event[k]) for k in ("event_id", "row_hash")):
            raise ValueError("Invalid reference")
        event_id = event["event_id"]
        when = timestamp(event["occurred_at"])
        score = event["confidence"]
        if (
            not when
            or not isinstance(event["kind"], str)
            or event["kind"] not in KINDS
            or type(score) not in (int, float)
            or not 0 <= score <= 1
        ):
            raise ValueError("Invalid evidence metadata")
        if event_id in seen:
            if seen[event_id] != event:
                raise ValueError("Conflicting event ID")
            continue
        seen[event_id] = event
        matches = statuses.get(event["row_hash"], [])
        if not matches:
            reason = "unmatched"
        elif len(matches) != 1:
            reason = "ambiguous_reference"
        elif matches[0] in LEGACY_APPLIED_STATUSES:
            # Portal 'applied' badge is weaker than verified submission evidence and
            # must never be silently upgraded to confirmed without review.
            reason = "legacy_applied_unconfirmed"
        elif matches[0] in UNCONFIRMED_SUBMISSION_STATUSES or matches[0] != "submitted":
            reason = "unconfirmed_submission"
        elif score < 0.9:
            reason = "low_confidence"
        else:
            reason = "matched"
        timeline.append(
            dict(
                event_id=event_id,
                occurred_at=when.isoformat(),
                kind=event["kind"],
                decision=reason,
                application_ref=event["row_hash"] if reason == "matched" else None,
            )
        )
    timeline.sort(key=lambda e: (e["occurred_at"], e["event_id"]))
    return dict(
        timeline=timeline,
        counts=dict(Counter(e["decision"] for e in timeline)),
        repeats=len(export["events"]) - len(seen),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projection", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    try:
        result = reconcile(
            json.loads(args.projection.read_text(encoding="utf-8")),
            json.loads(args.evidence.read_text(encoding="utf-8")),
        )
        print(json.dumps(result, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
