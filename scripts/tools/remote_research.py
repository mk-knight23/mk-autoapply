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
    enrich(platforms, folder, as_of)
    return sorted(platforms.values(), key=lambda p: p["name"].casefold())


def geography(country: str, allowed: list[str], excluded: list[str], worldwide: bool) -> str:
    """Only explicit listing-level country rules can establish geographic fit."""
    import re

    if not isinstance(allowed, list) or not isinstance(excluded, list) or type(worldwide) is not bool:
        raise ValueError("Invalid listing restrictions")
    if not all(isinstance(c, str) and re.fullmatch("[A-Z]{2}", c) for c in [country, *allowed, *excluded]):
        raise ValueError("Expected uppercase country codes")
    if set(allowed) & set(excluded) or worldwide and allowed:
        return "conflicting"
    if country in excluded or (allowed and country not in allowed):
        return "excluded"
    return "location_match" if worldwide or country in allowed else "unknown"


def enrich(platforms: dict, folder: Path, as_of: date) -> None:
    import json

    for key, p in platforms.items():
        p.update(id=key, conflicts=[], listings=[], stale_records=0)
    conflict_file = folder / "claim-conflicts.json"
    if conflict_file.is_file():
        data = json.loads(conflict_file.read_text())
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("conflicts"), list):
            raise ValueError("Invalid conflict export")
        for c in data["conflicts"]:
            if not isinstance(c, dict) or c.get("platform_id") not in platforms or not isinstance(c.get("title"), str):
                raise ValueError("Unknown conflict reference")
            if c.get("status") != "resolved":
                platforms[c["platform_id"]]["conflicts"].append(c["title"])
    export_conflicts = folder / "conflicts.json"
    if export_conflicts.is_file():
        data = json.loads(export_conflicts.read_text())
        if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("statements"), list):
            raise ValueError("Invalid conflicts.json export")
        for stmt in data["statements"]:
            if not isinstance(stmt, dict) or stmt.get("platform_id") not in platforms:
                raise ValueError("Unknown conflict statement reference")
            label = str(stmt.get("object") or stmt.get("subject") or stmt.get("claim_id") or "").strip()
            if label and label not in platforms[stmt["platform_id"]]["conflicts"]:
                platforms[stmt["platform_id"]]["conflicts"].append(label)
    freshness_file = folder / "freshness.json"
    if freshness_file.is_file():
        fdata = json.loads(freshness_file.read_text())
        if isinstance(fdata, dict) and isinstance(fdata.get("records"), list):
            for rec in fdata["records"]:
                if not isinstance(rec, dict):
                    continue
                pid = rec.get("platform_id")
                state = ((rec.get("assessment") or {}).get("state") or "").lower()
                if pid in platforms and state and state != "current":
                    platforms[pid]["stale_records"] += 1
    rules = folder / "listing-regions.json"
    if not rules.is_file():
        return
    data = json.loads(rules.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("Expected listing rules")
    for job in data["jobs"]:
        if (
            not isinstance(job, dict)
            or job.get("platform_id") not in platforms
            or not isinstance(job.get("title"), str)
        ):
            raise ValueError("Invalid listing")
        source = urlsplit(job.get("source_url", ""))
        if source.scheme != "https" or not source.hostname or source.username is not None:
            raise ValueError("Invalid listing source")
        observed = date.fromisoformat(str(job.get("checked_at", "")))
        if observed > as_of:
            raise ValueError("Future listing check")
        decision = geography(
            data.get("country", ""), job.get("allowed", []), job.get("excluded", []), job.get("worldwide", False)
        )
        if (as_of - observed).days > 30:
            decision = "stale"
        platforms[job["platform_id"]]["listings"].append(
            dict(
                title=job["title"],
                country=data["country"],
                decision=decision,
                source=source.geturl(),
                date=observed.isoformat(),
            )
        )
