"""Sync public job overflow queues into the shared catalog and optionally distribute.

Reads JSONL queue files (owner/candidate ATS overflow) and ingests public opportunities once
into the canonical registry's ``shared_jobs`` catalog, eliminating duplicate discovery across
candidates. Dry-run by default; ``--apply`` writes the catalog; ``--distribute`` pushes matching
shared jobs into each eligible candidate's isolated queues (respects STOP/paused candidates).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates.discovery_store import distribute_shared_jobs, ingest_shared_jobs  # noqa: E402
from core.candidates.storage import CandidateRegistry  # noqa: E402


def _candidate_queue_files(data_root: Path) -> list[Path]:
    files: list[Path] = []
    cand_root = data_root / "candidates"
    if cand_root.is_dir():
        for child in sorted(cand_root.iterdir()):
            if child.is_dir():
                for rel in ("queues/ats_overflow.jsonl", "queue/ats_overflow.jsonl", "queues/discovery_queue.jsonl"):
                    p = child / rel
                    if p.is_file():
                        files.append(p)
    legacy = Path.home() / ".mk-autoapply-live" / "queue" / "ats_overflow.jsonl"
    if legacy.is_file():
        files.append(legacy)
    return files


def _normalise_row(raw: dict[str, Any], source_file: Path) -> dict[str, Any]:
    title = str(raw.get("title") or "").strip()
    company = str(raw.get("company") or raw.get("employer") or "").strip()
    url = str(raw.get("url") or raw.get("apply_url") or "").strip()
    ats = str(raw.get("ats") or raw.get("ats_provider") or raw.get("source") or "").strip().lower()
    if ats.startswith("boards_api:"):
        ats = ""
    if "greenhouse" in url:
        ats = ats or "greenhouse"
    elif "lever.co" in url:
        ats = ats or "lever"
    elif "ashbyhq.com" in url:
        ats = ats or "ashby"
    location = str(raw.get("location") or "").strip()
    remote = bool(raw.get("remote_eligible") or raw.get("remote")) or bool(
        re.search(r"\b(remote|worldwide|anywhere|global)\b", f"{title} {location}", re.I)
    )
    return {
        "title": title,
        "employer": company,
        "url": url,
        "career_url": raw.get("career_url") or url,
        "ats_provider": ats,
        "location": location,
        "remote_eligible": remote,
        "source_platform": str(raw.get("source") or raw.get("source_platform") or source_file.stem).strip().lower(),
        "requisition_id": str(raw.get("job_id") or raw.get("requisition_id") or "").strip(),
        "discovered_at": str(raw.get("posted_at") or raw.get("discovered_at") or "").strip(),
        "expired": bool(raw.get("expired")),
    }


def load_jobs(queue_files: list[Path], *, limit: int = 5000) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in queue_files:
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if len(jobs) >= limit:
                return jobs
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(raw, dict):
                continue
            rec = _normalise_row(raw, path)
            key = rec["url"] or rec["title"] + "|" + rec["employer"]
            if not rec["title"] or not key or key in seen:
                continue
            seen.add(key)
            jobs.append(rec)
    return jobs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sync public queues into shared catalog (dry-run default).")
    ap.add_argument("--data-root", default=str(Path.home() / "mk-autoapply-data"))
    ap.add_argument("--queue", action="append", default=None, help="Queue JSONL file(s); default auto-discovers owner+candidate queues.")
    ap.add_argument("--apply", action="store_true", help="Write into shared_jobs catalog.")
    ap.add_argument("--distribute", action="store_true", help="Also distribute catalog jobs to eligible candidates (implies --apply).")
    ap.add_argument("--limit", type=int, default=5000)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    data_root = Path(args.data_root).expanduser().resolve()
    queue_files = [Path(q).expanduser() for q in args.queue] if args.queue else _candidate_queue_files(data_root)
    jobs = load_jobs(queue_files, limit=args.limit)
    payload: dict[str, Any] = {
        "data_root": str(data_root),
        "queue_files": [str(p) for p in queue_files],
        "jobs_loaded": len(jobs),
        "apply": bool(args.apply or args.distribute),
    }
    if not (args.apply or args.distribute):
        payload["dry_run"] = True
        payload["sample"] = jobs[:3]
    else:
        registry = CandidateRegistry(data_dir=data_root, repo_root=ROOT_DIR)
        payload["ingest"] = ingest_shared_jobs(registry, jobs)
        if args.distribute:
            payload["distribution"] = distribute_shared_jobs(registry)
    print(json.dumps(payload, indent=2, sort_keys=True) if args.json else
          f"[shared-discovery] loaded={len(jobs)} apply={payload['apply']} "
          + (f"result={payload}" if payload["apply"] else "(dry-run)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
