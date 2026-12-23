"""Read Global Remote's public research CSVs without connecting to job boards."""

import csv
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit


def records(folder: Path, name: str, required: set[str]) -> list[dict[str, str]]:
    with (folder / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        if not required.union({"id"}).issubset(headers) or len(headers) != len(set(headers)):
            raise ValueError(f"Invalid {name} columns")
        seen = set()
        rows = []
        for row in reader:
            if None in row or None in row.values() or not row["id"].strip() or row["id"] in seen:
                raise ValueError(f"Invalid or duplicate {name} row")
            seen.add(row["id"])
            rows.append(row)
        return rows


def research(folder: Path, as_of: date) -> list[dict]:
    platforms: dict[str, dict] = {}
    for row in records(folder, "platforms", {"name", "category", "summary"}):
        platforms[row["id"]] = dict(
            name=row["name"], category=row["category"], summary=row["summary"], geo=[], prices=[], claims=0
        )
    for name, keys in (
        ("claims", {"dimension", "text", "status", "confidence", "retrieved_at"}),
        (
            "pricing",
            {
                "audience",
                "plan_name",
                "amount",
                "currency",
                "currency_display",
                "billing_period",
                "conditions",
                "observed_at",
            },
        ),
    ):
        for row in records(folder, name, keys | {"platform_id", "source_url"}):
            platform = platforms.get(row["platform_id"])
            if platform is None:
                raise ValueError(f"Unknown platform in {name}")
            if name == "claims":
                platform["claims"] += 1
                if row["dimension"] != "Geography":
                    continue
            elif row["audience"] != "candidate":
                continue
            source = urlsplit(row["source_url"])
            if source.scheme != "https" or not source.hostname or source.username is not None:
                raise ValueError("Invalid evidence URL")
            raw = row["retrieved_at"] if name == "claims" else row["observed_at"]
            observed = date.fromisoformat(raw[:10])
            age = (as_of - observed).days
            if age < 0:
                raise ValueError("Future research observation")
            meta = dict(date=observed.isoformat(), source=row["source_url"], review=age > 90)
            if name == "claims":
                platform["geo"].append(
                    dict(**meta, text=row["text"], status=row["status"], confidence=row["confidence"])
                )
            else:
                platform["prices"].append(
                    dict(
                        **meta,
                        plan=row["plan_name"],
                        amount=row["amount"],
                        currency=row["currency"] or row["currency_display"],
                        period=row["billing_period"],
                        conditions=row["conditions"],
                    )
                )
    return sorted(platforms.values(), key=lambda p: p["name"].casefold())
