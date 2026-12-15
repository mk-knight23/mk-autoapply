"""Capture and execute offsite ATS overflow URLs (Greenhouse, Lever) collected by Wellfound & ZipRecruiter."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from core.common.company_guard import guard_reason as company_guard_reason
from core.common.logger import get_logger
from core.common.resumes import select_resume_for_job
from core.platforms.ats import ashby, greenhouse, lever, workable

logger = get_logger(__name__)
_OVERFLOW_LOCK = threading.Lock()
_ATS_DRIVERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "workable": workable,
}


def classify_ats(url: str) -> str:
    """Classify an external job URL into greenhouse, lever, ashby, workable, or other."""
    low = (url or "").lower()
    if "greenhouse.io" in low or "gh_jid=" in low or "grnh.se" in low:
        return "greenhouse"
    if "lever.co" in low:
        return "lever"
    if "ashbyhq.com" in low:
        return "ashby"
    if "workable.com" in low:
        return "workable"
    if "teamtailor.com" in low:
        return "teamtailor"
    if "breezy.hr" in low:
        return "breezy"
    if "smartrecruiters.com" in low:
        return "smartrecruiters"
    if "bamboohr.com" in low:
        return "bamboohr"
    return "other"


def record_overflow_url(
    source: str,
    title: str,
    company: str,
    url: str,
    queue_path: str = "queue/ats_overflow.jsonl",
    posted_at: str = "",
) -> bool:
    """Append a unique external ATS URL to queue/ats_overflow.jsonl."""
    clean_url = (url or "").strip()
    if not clean_url or not clean_url.startswith("http"):
        return False

    target = Path(queue_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _OVERFLOW_LOCK:
        seen: set[str] = set()
        if target.exists():
            for line in target.read_text(encoding="utf-8").splitlines():
                raw = line.strip()
                if not raw:
                    continue
                try:
                    seen.add(str(json.loads(raw).get("url") or "").strip())
                except json.JSONDecodeError:
                    continue
        if clean_url in seen:
            return False

        row = {
            "ats": classify_ats(clean_url),
            "source": source,
            "title": title,
            "company": company,
            "url": clean_url,
        }
        if posted_at:
            # Recency is the strongest response lever (apply within 72h), so the queue has to
            # remember when a job was posted instead of discarding it at enqueue time.
            row["posted_at"] = str(posted_at)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def apply_overflow_item(
    page: Any,
    item: dict[str, Any],
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
) -> dict[str, Any]:
    """Route a supported Greenhouse, Lever, Ashby, or Workable overflow item to its ATS driver."""
    url = str(item.get("url") or "").strip()
    ats_type = str(item.get("ats") or classify_ats(url))
    if ats_type == "other" and "gh_jid=" in url.lower():
        ats_type = "greenhouse"
    title = str(item.get("title") or "")
    company = str(item.get("company") or "")
    _gate = company_guard_reason(company)
    if _gate:
        return {"status": "skipped", "reason": _gate, "url": url}
    job_profile = dict(profile or {})
    job_profile["resumePath"] = select_resume_for_job(title, job_profile)

    driver = _ATS_DRIVERS.get(ats_type)
    if not driver:
        return {"status": "skipped", "reason": f"unsupported_ats_{ats_type}", "url": url}

    try:
        return driver.apply_to_job(
            page=page,
            job_url=url,
            answer_bank=answer_bank,
            profile=job_profile,
            send=send,
            answers_path=answers_path,
            job_title=title,
            company=company,
        )
    except Exception as exc:
        logger.error("ATS overflow apply failed (%s): %s", url, exc)
        return {"status": "failed", "reason": str(exc), "url": url}
