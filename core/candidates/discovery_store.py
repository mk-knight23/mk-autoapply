"""Shared public job discovery catalog and deterministic per-candidate distribution."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from core.candidates.context import _read_json_dict
from core.candidates.storage import CandidateRegistry
from core.common.public_listing import _EXPIRED_TITLE_RE, compute_shared_job_key, normalize_public_job_url
from core.direct.ats import detect_ats, is_supported_ats


def ingest_shared_jobs(registry: CandidateRegistry, jobs: list[dict[str, Any]]) -> dict[str, int]:
    """Normalize, deduplicate, and store public job listings once for shared distribution."""
    ingested = 0
    expired_count = 0
    skipped = 0
    for raw in jobs:
        if not isinstance(raw, dict):
            skipped += 1
            continue
        title = str(raw.get("title") or "").strip()
        canon_url = normalize_public_job_url(str(raw.get("url") or raw.get("career_url") or ""))
        canon_career = normalize_public_job_url(str(raw.get("career_url") or ""))
        if not title and not canon_url:
            skipped += 1
            continue
        is_expired = bool(raw.get("expired")) or bool(_EXPIRED_TITLE_RE.search(title))
        ats = str(raw.get("ats_provider") or "").strip().lower() or detect_ats(canon_career or canon_url)
        payload = {
            "job_key": str(raw.get("job_key") or "").strip() or compute_shared_job_key({**raw, "url": canon_url, "career_url": canon_career}),
            "source_platform": str(raw.get("source_platform") or raw.get("platform") or "").strip().lower(),
            "url": canon_url,
            "employer": str(raw.get("employer") or raw.get("company") or "").strip(),
            "employer_domain": str(raw.get("employer_domain") or "").strip().lower(),
            "title": title,
            "location": str(raw.get("location") or "").strip(),
            "remote_eligible": bool(raw.get("remote_eligible") or raw.get("remote")),
            "ats_provider": ats,
            "requisition_id": str(raw.get("requisition_id") or "").strip(),
            "career_url": canon_career,
            "discovered_at": str(raw.get("discovered_at") or "").strip(),
            "expired": is_expired,
        }
        registry.record_shared_job(payload)
        ingested += 1
        if is_expired:
            expired_count += 1

    pub_dir = registry.data_dir / "shared" / "public_jobs"
    pub_dir.mkdir(parents=True, exist_ok=True)
    snapshot = registry.list_shared_jobs(include_expired=False, limit=1000)
    (pub_dir / "catalog.json").write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"ingested": ingested, "expired": expired_count, "skipped": skipped, "active_catalog": len(snapshot)}


def _matches_role_term(title_low: str, term: str) -> bool:
    clean = " ".join(re.sub(r"[^a-z0-9+ ]+", " ", str(term or "").lower()).split())
    norm_title = " ".join(re.sub(r"[^a-z0-9+ ]+", " ", str(title_low or "").lower()).split())
    if not clean or not norm_title:
        return False
    if re.search(rf"(?<![a-z0-9]){re.escape(clean)}(?![a-z0-9])", norm_title):
        return True
    tokens = [tok for tok in clean.split() if len(tok) >= 2]
    if not tokens:
        return False
    return all(
        re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", norm_title) is not None
        for tok in tokens
    )


def matches_candidate_preferences(
    job: dict[str, Any],
    preferences: dict[str, Any],
    profile: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Deterministically evaluate whether a shared public job matches a candidate's preferences."""
    if job.get("expired"):
        return False, "expired"

    allowed_plats = [str(p).strip().lower() for p in (preferences.get("allowed_platforms") or []) if str(p).strip()]
    src_plat = str(job.get("source_platform") or "").strip().lower()
    if allowed_plats and src_plat and src_plat not in allowed_plats:
        # Allow matching ATS jobs if 'ats' is permitted for this candidate.
        ats = str(job.get("ats_provider") or "").strip().lower()
        if not ("ats" in allowed_plats and is_supported_ats(ats)):
            return False, f"platform_excluded:{src_plat}"

    employer_low = str(job.get("employer") or "").strip().lower()
    domain_low = str(job.get("employer_domain") or "").strip().lower()
    for excl in preferences.get("excluded_employers") or []:
        ex = str(excl).strip().lower()
        if ex and (ex in employer_low or (domain_low and ex in domain_low)):
            return False, f"excluded_employer:{ex}"

    title = str(job.get("title") or "").strip()
    title_low = title.lower()
    for bad_kw in preferences.get("excluded_keywords") or []:
        kw = str(bad_kw).strip().lower()
        if kw and kw in title_low:
            return False, f"excluded_keyword:{kw}"

    loc_low = str(job.get("location") or "").strip().lower()
    is_remote_job = bool(job.get("remote_eligible")) or "remote" in loc_low or "remote" in title_low
    if bool(preferences.get("remote_only")) and not is_remote_job:
        return False, "not_remote"

    target_countries = [str(c).strip().lower() for c in (preferences.get("target_countries") or []) if str(c).strip()]
    if target_countries and not any(c in {"any", "global", "worldwide"} for c in target_countries):
        loc_or_remote_ok = "worldwide" in loc_low or "global" in loc_low or "anywhere" in loc_low
        country_hit = any(c in loc_low for c in target_countries)
        if not (country_hit or (loc_or_remote_ok and is_remote_job)):
            return False, "country_mismatch"

    prof_roles = (profile or {}).get("targetRoles") or []
    target_roles = [str(r).strip() for r in (preferences.get("target_roles") or prof_roles) if str(r).strip()]
    if target_roles and not any(_matches_role_term(title_low, term) for term in target_roles):
        return False, "role_mismatch"

    return True, "matched"


def _existing_queue_keys(queue_path: Path) -> set[str]:
    keys: set[str] = set()
    if not queue_path.is_file():
        return keys
    for line in queue_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        k = str(row.get("job_key") or row.get("url") or "").strip()
        if k:
            keys.add(k)
    return keys


from core.candidates.allowlist import load_allowlist  # noqa: E402


def distribute_shared_jobs(
    registry: CandidateRegistry,
    *,
    candidate_ids: list[str] | None = None,
    limit: int = 500,
) -> dict[str, dict[str, Any]]:
    """Distribute shared non-expired public jobs into each eligible candidate's isolated queues."""
    jobs = registry.list_shared_jobs(include_expired=False, limit=limit)
    if candidate_ids:
        candidates = [registry.get_candidate(cid) for cid in candidate_ids]
    else:
        candidates = registry.list_candidates(include_archived=False)

    allowlist = load_allowlist(registry.data_dir)
    summary: dict[str, dict[str, Any]] = {}
    for rec in candidates:
        cid = rec["candidate_id"]
        ctx = registry.get_context(cid)
        if allowlist is not None and cid not in allowlist:
            summary[cid] = {"queued": 0, "ats_overflow": 0, "skipped": len(jobs), "reason": "not_in_campaign_allowlist"}
            continue
        if rec.get("status") == "archived" or ctx.stop_file.exists():
            summary[cid] = {"queued": 0, "ats_overflow": 0, "skipped": len(jobs), "reason": "stopped_or_archived"}
            continue
        prefs = _read_json_dict(ctx.preferences_path)
        prof = _read_json_dict(ctx.profile_path)
        ctx.queues_dir.mkdir(parents=True, exist_ok=True)
        q_file = ctx.queues_dir / "discovery_queue.jsonl"
        overflow_file = ctx.queues_dir / "ats_overflow.jsonl"
        seen = _existing_queue_keys(q_file)

        queued = 0
        ats_added = 0
        skipped = 0
        new_lines: list[str] = []
        ats_batch: list[dict[str, Any]] = []
        for job in jobs:
            ok, _reason = matches_candidate_preferences(job, prefs, prof)
            if not ok:
                skipped += 1
                continue
            jkey = str(job.get("job_key") or job.get("url") or "")
            if jkey in seen or str(job.get("url") or "") in seen:
                skipped += 1
                continue
            seen.add(jkey)
            record = {
                "job_key": jkey,
                "source_platform": job.get("source_platform", ""),
                "title": job.get("title", ""),
                "company": job.get("employer", ""),
                "employer_domain": job.get("employer_domain", ""),
                "url": job.get("career_url") or job.get("url") or "",
                "location": job.get("location", ""),
                "remote_eligible": bool(job.get("remote_eligible")),
                "ats_provider": job.get("ats_provider", ""),
                "requisition_id": job.get("requisition_id", ""),
            }
            new_lines.append(json.dumps(record, ensure_ascii=False))
            queued += 1
            target_url = str(record["url"] or "")
            ats = str(record["ats_provider"] or "").lower()
            if target_url and (is_supported_ats(ats) or ats == "mygreenhouse"):
                ats_batch.append({
                    "source": f"shared:{record['source_platform'] or 'catalog'}",
                    "title": str(record["title"]),
                    "company": str(record["company"]),
                    "url": target_url,
                    "posted_at": str(job.get("discovered_at") or ""),
                })

        if ats_batch:
            from core.platforms.ats.overflow import record_overflow_urls

            ats_added = record_overflow_urls(ats_batch, queue_path=str(overflow_file))

        if new_lines:
            with q_file.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(new_lines) + "\n")

        summary[cid] = {"queued": queued, "ats_overflow": ats_added, "skipped": skipped}
    return summary
