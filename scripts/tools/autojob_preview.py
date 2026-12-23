"""Preview saved AUTOJOB rows and rehearse selected imports in disposable storage."""

import argparse
from collections import Counter
from contextlib import chdir
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from core.common.company_guard import company_identifiers
from scripts.tools.discovery_preview import preview, text

AI = re.compile(r"(?<![A-Za-z0-9])ai(?![A-Za-z0-9])", re.I)
BOARDS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
}
MARKETS = {
    "uae": {"ae", "uae", "united arab emirates"},
    "uk": {"uk", "gb", "united kingdom"},
    "usa": {"us", "usa", "united states", "united states of america"},
}


def adapt(job: dict) -> dict:
    url = text(job.get("url"))
    try:
        parts = urlsplit(url)
        board = BOARDS.get(parts.hostname or "", "") if parts.port in (None, 443) else ""
    except ValueError:
        board = ""
    if not board:
        return {}
    posting = dict(
        id=job.get("id"),
        title=job.get("title"),
        text=job.get("title"),
        absolute_url=url,
        hostedUrl=url,
        jobUrl=url,
        status=job.get("status"),
        expired=job.get("expired"),
        closed=job.get("closed"),
        isListed=job.get("isListed"),
    )
    return dict(source=board, company=job.get("company"), domain=job.get("domain"), posting=posting)


def classify(data: dict, market: str) -> dict:
    jobs = data.get("jobs")
    if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
        raise ValueError("Expected a jobs array of saved records")
    if market not in {*MARKETS, "all", "remote"}:
        raise ValueError("Unknown market")
    report = preview(
        dict(
            observed_at=data.get("observed_at"),
            catalog=data.get("catalog", []),
            histories={"pilot": data.get("history", [])},
            listings=[adapt(j) for j in jobs],
        )
    )
    checks = {c["index"]: c for c in report["candidates"]["pilot"]["checks"]}
    for row, job in zip(report["rows"], jobs, strict=True):
        field = next((k for k in ("title", "description") if AI.search(text(job.get(k)))), None)
        row["ai_evidence"] = field
        row["location"] = text(job.get("location"))
        row["remote_eligible"] = job.get("remote") is True
        if row["decision"] != "new":
            route = "manual_review" if row["decision"] in {"invalid", "review"} else row["decision"]
        elif checks[row["index"]]["decision"] != "unblocked":
            route = "guard_hold"
        elif text(job.get("status")).lower() not in {"", "open", "scraped", "scored", "not_ai"}:
            route = "manual_review"
        elif not field:
            route = "not_ai"
        elif market == "remote" and not row["remote_eligible"]:
            route = "market_mismatch"
        elif market in MARKETS and text(job.get("country")).casefold() not in MARKETS[market]:
            route = "market_mismatch"
        else:
            route = "eligible_for_rehearsal"
        row["route"] = route
    report["route_counts"] = dict(Counter(row["route"] for row in report["rows"]))
    return report


def rehearse(report: dict, selected: list[int], root: Path, preferences: dict) -> dict:
    from core.candidates import CandidateRegistry, ingest_shared_jobs, distribute_shared_jobs

    allowed = {r["index"]: r for r in report["rows"] if r["route"] == "eligible_for_rehearsal"}
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= allowed.keys():
        raise ValueError("Select unique eligible row indexes only")
    seen: set[str] = set()
    for index in selected:
        row = allowed[index]
        keys = company_identifiers(row["employer"], row["url"], row["employer_domain"])
        if not keys or keys & seen:
            raise ValueError("Select a single identifiable opening per company")
        seen.update(keys)
    registry = CandidateRegistry(data_dir=root / "sandbox", repo_root=root)
    candidate = registry.create_candidate(
        full_name="Synthetic Pilot", live_apply_allowed=False, preferences=preferences
    )
    cid = candidate["candidate_id"]
    batch = [
        dict(
            **allowed[i],
            source_platform="autojob",
            ats_provider=allowed[i]["source"],
            discovered_at=report["observed_at"],
        )
        for i in selected
    ]

    def distribute() -> dict:
        ingest_shared_jobs(registry, batch)
        return distribute_shared_jobs(registry, candidate_ids=[cid], limit=len(batch))[cid]

    initial = distribute()
    replay = distribute()
    if replay["queued"] or replay["ats_overflow"]:
        raise ValueError("Replay added duplicate records")
    return dict(initial=initial, replay=replay)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--market", choices=["all", "remote", *MARKETS], default="all")
    parser.add_argument("--rehearse", type=int, nargs="+", metavar="INDEX")
    args = parser.parse_args()
    try:
        data = json.loads(args.fixture.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("preferences", {}), dict):
            raise ValueError("Expected a JSON object and optional preferences object")
        report = classify(data, args.market)
        if args.rehearse:
            # Import the registry only inside the isolated CLI workspace. Driver imports initialize logs.
            with TemporaryDirectory() as folder, chdir(folder):
                report["sandbox"] = rehearse(report, args.rehearse, Path.cwd(), data.get("preferences", {}))
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
