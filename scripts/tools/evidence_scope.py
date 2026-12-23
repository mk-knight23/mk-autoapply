"""Prepare a private ledger projection and opaque export scope for one candidate."""

import argparse
import csv
import json
from pathlib import Path
import secrets

from scripts.tools.evidence_preview import FIELDS, OPAQUE, row_hash


def prepare(ledger: Path, destination: Path, candidate: str) -> int:
    if not OPAQUE.fullmatch(candidate):
        raise ValueError("Use a 32-character lowercase hexadecimal candidate alias")
    applications = []
    with ledger.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        if not set(FIELDS) <= set(headers) or len(set(headers)) != len(headers):
            raise ValueError("Missing or duplicated ledger columns")
        for row in reader:
            if row["status"] in {
                "submitted",
                "submission_unknown",
                "needs_review",
                "unknown_result_after_submit",
                "applied",
            }:
                applications.append({k: row[k] for k in FIELDS})
    refs = [row_hash(row) for row in applications]
    if not refs or len(refs) != len(set(refs)):
        raise ValueError("Empty or ambiguous application scope")
    destination.mkdir(mode=0o700)
    for name, record in (
        ("projection", dict(candidate=candidate, applications=applications)),
        ("scope", dict(candidate=candidate, references=refs)),
    ):
        with (destination / f"{name}.json").open("x", encoding="utf-8") as output:
            json.dump(record, output, indent=2)
    return len(refs)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--candidate", default=secrets.token_hex(16))
    args = parser.parse_args()
    try:
        count = prepare(args.ledger, args.destination, args.candidate)
        print(f"Prepared {count} references for {args.candidate}")
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
