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
from scripts.tools.discovery_preview import preview, text, timestamp
from scripts.tools.autojob_stage import digest, local_summary, stage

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
    # AUTOJOB ids are listing fingerprints. Use the board's own posting ID for guards.
    path = parts.path.rstrip("/").removesuffix("/apply")
    match = re.fullmatch(r"/[^/]+/jobs/([0-9]+)" if board == "greenhouse" else r"/[^/]+/([a-zA-Z0-9_-]+)", path)
    if (
        not match
        or not text(job.get("id"))
        or not re.fullmatch(r"/[A-Za-z0-9_.-]+/.*", path)
        or path.split("/")[1] in {".", ".."}
    ):
        return {}
    if parts.username is not None or parts.scheme != "https":
        return {}
    url = f"https://{parts.hostname}{path}"
    posting = dict(
        id=match.group(1),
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
    total = data.get("total", len(jobs))
    if type(total) is not int or total < len(jobs):
        raise ValueError("Invalid export total")
    for item in jobs:
        for name in ("source", "title", "company", "location", "domain", "jd_text", "description", "country"):
            if item.get(name) is not None and not isinstance(item[name], str):
                raise ValueError(f"Invalid listing field: {name}")
    coverage: dict[str, Counter] = {}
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
        field = next((k for k in ("title", "jd_text", "description") if AI.search(text(job.get(k)))), None)
        row["ai_evidence"] = field
        row["location"] = text(job.get("location"))
        row["remote_eligible"] = job.get("remote") is True
        posted = timestamp(job.get("posted_at"))
        observed = timestamp(report["observed_at"])
        if posted and observed and posted <= observed:
            row.update(posted_at=posted.isoformat(), age_days=(observed - posted).days)
        deadline = timestamp(job.get("deadline"))
        if row["decision"] != "new":
            route = "manual_review" if row["decision"] in {"invalid", "review"} else row["decision"]
        elif job.get("applied_at") or job.get("dismissed_at") or not isinstance(job.get("status", ""), str):
            route = "manual_review"
        elif job.get("deadline") and not deadline:
            route = "manual_review"
        elif deadline and observed and deadline <= observed:
            route = "closed"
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
        origin = text(job.get("source")) or row.get("source", "unknown")
        coverage.setdefault(origin, Counter())[route] += 1
    report["snapshot"] = dict(rows=len(jobs), total=total, partial=len(jobs) < total)
    report["source_coverage"] = coverage
    report["review_id"] = digest([data, market])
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
    path = registry.get_context(cid).queues_dir / "discovery_queue.jsonl"
    records = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return dict(initial=initial, replay=replay, records=records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--market", choices=["all", "remote", *MARKETS], default="all")
    parser.add_argument("--rehearse", type=int, nargs="+", metavar="INDEX")
    parser.add_argument("--observed-at", help="Timestamp for an AUTOJOB API snapshot")
    parser.add_argument("--stage", metavar="PILOT")
    parser.add_argument("--review-id")
    parser.add_argument("--ollama-model")
    args = parser.parse_args()
    try:
        data = json.loads(args.fixture.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("preferences", {}), dict):
            raise ValueError("Expected a JSON object and optional preferences object")
        if args.observed_at:
            data["observed_at"] = args.observed_at
        report = classify(data, args.market)
        if args.stage is not None and (not args.rehearse or args.review_id != report["review_id"]):
            raise ValueError("Staging requires selected indexes and the matching preview --review-id")
        if args.ollama_model and not args.rehearse:
            raise ValueError("Select listings with --rehearse before requesting summaries")
        if args.rehearse:
            # Import the registry only inside the isolated CLI workspace. Driver imports initialize logs.
            with TemporaryDirectory() as folder, chdir(folder):
                report["sandbox"] = rehearse(report, args.rehearse, Path.cwd(), data.get("preferences", {}))
            records = report["sandbox"].pop("records")
            if args.stage is not None:
                if len(records) != len(args.rehearse):
                    raise ValueError("Candidate preferences excluded a selection. Review the batch again")
                report["stage"] = stage(args.stage, records, report["observed_at"])
            if args.ollama_model:
                report["summaries"] = {
                    i: local_summary(
                        args.ollama_model,
                        text(data["jobs"][i].get("jd_text")) or text(data["jobs"][i].get("description")),
                    )
                    for i in args.rehearse
                }
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
