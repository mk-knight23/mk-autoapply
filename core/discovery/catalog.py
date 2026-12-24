"""Shared discovery catalog writer with provenance, content hashes and run statistics.

Wraps ``core.candidates.discovery_store.ingest_shared_jobs`` (the canonical ``shared_jobs``
table) and adds:
  * canonical ``NormalizedJob`` validation before ingestion,
  * content-hash change detection (new / duplicate / changed) kept in a sidecar JSON so the
    registry schema does not have to change,
  * a machine-readable provenance log per discovery run (``shared/discovery_runs.jsonl``).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Iterable

from core.candidates.discovery_store import ingest_shared_jobs
from core.candidates.storage import CandidateRegistry
from core.discovery.schema import NormalizedJob, to_shared_catalog_row, validate_job


def _meta_path(data_dir: Path) -> Path:
    return Path(data_dir) / "shared" / "catalog_meta.json"


def _load_meta(data_dir: Path) -> dict[str, Any]:
    path = _meta_path(data_dir)
    if not path.is_file():
        return {"hashes": {}, "provider_stats": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw.setdefault("hashes", {})
            raw.setdefault("provider_stats", {})
            return raw
    except (OSError, json.JSONDecodeError):
        pass
    return {"hashes": {}, "provider_stats": {}}


def _save_meta(data_dir: Path, meta: dict[str, Any]) -> None:
    path = _meta_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def ingest_jobs(
    registry: CandidateRegistry,
    jobs: Iterable[NormalizedJob | dict[str, Any]],
    *,
    provider: str = "",
    run_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate, dedupe, hash and ingest public jobs into the shared catalog."""
    normalized: list[NormalizedJob] = []
    invalid = 0
    for raw in jobs:
        job = raw if isinstance(raw, NormalizedJob) else NormalizedJob(**{k: v for k, v in raw.items() if k in NormalizedJob.__dataclass_fields__})
        ok, _missing = validate_job(job)
        if not ok:
            invalid += 1
            continue
        normalized.append(job)

    data_dir = Path(registry.data_dir)
    meta = _load_meta(data_dir)
    hashes: dict[str, str] = meta.get("hashes", {})
    seen_this_run: set[str] = set()
    new_jobs: list[NormalizedJob] = []
    duplicates = 0
    changed = 0
    for job in normalized:
        if job.job_key in seen_this_run:
            duplicates += 1
            continue
        seen_this_run.add(job.job_key)
        prior = hashes.get(job.job_key)
        if prior is not None and prior == job.content_hash:
            duplicates += 1
            continue
        if prior is not None and prior != job.content_hash:
            changed += 1
        hashes[job.job_key] = job.content_hash
        new_jobs.append(job)

    ingest_result = {"ingested": 0, "expired": 0, "skipped": 0, "active_catalog": 0}
    if new_jobs:
        ingest_result = ingest_shared_jobs(registry, [to_shared_catalog_row(j) for j in new_jobs])
    else:
        ingest_result["active_catalog"] = len(registry.list_shared_jobs(include_expired=False, limit=1000))

    provider_key = provider or (new_jobs[0].source_provider if new_jobs else "unknown")
    pstats = dict(meta.get("provider_stats", {}).get(provider_key, {}))
    pstats["runs"] = int(pstats.get("runs", 0)) + 1
    pstats["jobs_seen"] = int(pstats.get("jobs_seen", 0)) + len(normalized)
    pstats["jobs_new"] = int(pstats.get("jobs_new", 0)) + ingest_result.get("ingested", 0)
    pstats["duplicates"] = int(pstats.get("duplicates", 0)) + duplicates
    pstats["changed"] = int(pstats.get("changed", 0)) + changed
    pstats["invalid"] = int(pstats.get("invalid", 0)) + invalid
    pstats["last_run_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    meta.setdefault("provider_stats", {})[provider_key] = pstats
    _save_meta(data_dir, meta)

    summary = {
        "provider": provider_key,
        "received": len(normalized) + invalid,
        "valid": len(normalized),
        "invalid": invalid,
        "new": len(new_jobs),
        "changed": changed,
        "duplicates_removed": duplicates,
        "ingest": ingest_result,
        "provider_stats": pstats,
    }
    runs_log = data_dir / "shared" / "discovery_runs.jsonl"
    runs_log.parent.mkdir(parents=True, exist_ok=True)
    record = dict(summary)
    if run_stats:
        record["run_stats"] = run_stats
    record["at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with runs_log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return summary
