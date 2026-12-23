"""Build a standalone private dashboard from one candidate's local snapshots."""

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
from typing import Any

from scripts.tools.remote_research import research
from scripts.tools.dashboard_data import workspace_data, coverage_data
from scripts.tools.evidence_preview import reconcile, row_hash


def render(
    projection: dict,
    evidence: dict | None,
    *,
    workspace: dict | None = None,
    tasks: dict | None = None,
    discovery: dict | None = None,
    remote: Path | None = None,
    snapshot_scope: str = "synthetic",
    stale_integrations: list[str] | None = None,
) -> str:
    result = reconcile(projection, evidence if evidence is not None else {"schema": "evidence.v1", "events": []})
    jobs = []
    for row in projection["applications"]:
        jobs.append(
            dict(
                ref=row_hash(row),
                company=row["company"],
                title=row["title"],
                platform=row["platform"],
                date=row["timestamp"][:10],
                status=row["status"],
            )
        )
    unresolved = [
        j["ref"]
        for j in jobs
        if j["status"] in {"submission_unknown", "unknown_result_after_submit", "needs_review", "applied"}
    ]
    payload = dict(
        **workspace_data(projection["candidate"], {j["ref"] for j in jobs}, workspace, tasks),
        sources=coverage_data(discovery),
        platforms=research(remote, datetime.now(UTC).date()) if remote else [],
        jobs=jobs,
        events=result["timeline"],
        connected=evidence is not None,
        snapshot_scope=snapshot_scope,
        unresolved_refs=unresolved,
        stale_integrations=list(stale_integrations or ([] if remote else ["remote_research_absent"])),
        built=datetime.now(UTC).strftime("%d %b %Y · %H:%M UTC"),
    )
    template = Path(__file__).with_name("private_dashboard.html").read_text(encoding="utf-8")
    return template.replace("__DATA__", json.dumps(payload).replace("<", r"\u003c"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projection", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--evidence", type=Path)
    for option in ("workspace", "tasks", "discovery"):
        parser.add_argument("--" + option, type=Path)
    parser.add_argument("--remote", type=Path, help="Global Remote CSV export directory")
    args = parser.parse_args()
    try:
        projection = json.loads(args.projection.read_text(encoding="utf-8"))
        evidence = json.loads(args.evidence.read_text(encoding="utf-8")) if args.evidence else None
        if args.evidence and evidence is None:
            raise ValueError("Invalid evidence snapshot")
        output = args.output.resolve()
        if output.suffix.lower() != ".html" or output.is_relative_to(Path(__file__).resolve().parents[2]):
            raise ValueError("Choose a new private .html file outside the repository")
        options: dict[str, Any] = {}
        for key in ("workspace", "tasks", "discovery"):
            path = getattr(args, key)
            if path:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("Expected JSON object for " + key)
                options[key] = data
        html = render(projection, evidence, remote=args.remote, **options)
        with os.fdopen(os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as f:
            f.write(html)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
