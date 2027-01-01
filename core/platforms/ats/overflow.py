"""Capture and execute offsite ATS overflow URLs (Greenhouse, Lever) collected by Wellfound & ZipRecruiter."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from core.common import page_recovery
from core.common.company_guard import guard_reason as company_guard_reason
from core.verification import reservations
from core.common.logger import get_logger
from core.common.resumes import select_resume_for_job
from core.direct.ats import detect_ats
from core.direct.engine import apply_direct_job
from core.platforms.ats import ashby, greenhouse, lever, smartrecruiters, teamtailor, workable

logger = get_logger(__name__)
_OVERFLOW_LOCK = threading.Lock()


def _candidate_answers_path(unknown_answers_path: str | Path | None) -> Path | None:
    """Locate the candidate's answers.json next to logs/unknown_questions.json."""
    try:
        if not unknown_answers_path:
            return None
        p = Path(str(unknown_answers_path)).resolve()
        # .../<workspace>/logs/unknown_questions.json  ->  .../<workspace>/answers.json
        cand = p.parent.parent / "answers.json"
        return cand if cand.is_file() else None
    except Exception:  # noqa: BLE001
        return None


_ATS_DRIVERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "workable": workable,
    "teamtailor": teamtailor,
    "smartrecruiters": smartrecruiters,
}


def classify_ats(url: str) -> str:
    """Classify an external job URL into its ATS vendor (legacy names kept).

    Delegates to the central detector in ``core.direct.ats``; the historical vocabulary is
    preserved: unknown → ``other``, my.greenhouse.io → ``greenhouse``.
    """
    ats = detect_ats(url)
    if ats == "mygreenhouse":
        return "greenhouse"
    if ats == "custom":
        return "other"
    return ats


def _valid_overflow_url(url: str) -> str:
    from core.common.public_listing import normalize_public_job_url

    clean_url = normalize_public_job_url((url or "").strip()) or (url or "").strip()
    if not clean_url or not clean_url.startswith("http"):
        return ""
    low_url = clean_url.lower()
    if any(b in low_url for b in ("evil.test", "example.com", "localhost", "indeed.com/onboarding", "indeed.com/thirdpartysignin")):
        return ""
    return clean_url


def record_overflow_urls(
    items: list[dict[str, Any]],
    queue_path: str = "queue/ats_overflow.jsonl",
) -> int:
    """Batch-append unique normalized external ATS URLs to queue/ats_overflow.jsonl under a single lock."""
    from core.common.filelock import locked_path
    from core.common.public_listing import normalize_public_job_url

    if not items:
        return 0
    target = Path(queue_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with _OVERFLOW_LOCK, locked_path(target):
        seen: set[str] = set()
        if target.exists():
            for line in target.read_text(encoding="utf-8").splitlines():
                raw = line.strip()
                if not raw:
                    continue
                try:
                    u = str(json.loads(raw).get("url") or "").strip()
                except json.JSONDecodeError:
                    continue
                if u:
                    seen.add(normalize_public_job_url(u) or u)
        rows_to_write: list[str] = []
        for item in items:
            clean_url = _valid_overflow_url(str(item.get("url") or ""))
            if not clean_url or clean_url in seen:
                continue
            seen.add(clean_url)
            row: dict[str, Any] = {
                "ats": classify_ats(clean_url),
                "source": str(item.get("source") or ""),
                "title": str(item.get("title") or ""),
                "company": str(item.get("company") or ""),
                "url": clean_url,
            }
            posted_at = str(item.get("posted_at") or "").strip()
            if posted_at:
                # Recency is the strongest response lever (apply within 72h), so the queue has to
                # remember when a job was posted instead of discarding it at enqueue time.
                row["posted_at"] = posted_at
            rows_to_write.append(json.dumps(row, ensure_ascii=False) + "\n")
            added += 1
        if rows_to_write:
            with target.open("a", encoding="utf-8") as handle:
                handle.writelines(rows_to_write)
    return added


def record_overflow_url(
    source: str,
    title: str,
    company: str,
    url: str,
    queue_path: str = "queue/ats_overflow.jsonl",
    posted_at: str = "",
) -> bool:
    """Append a unique external ATS URL to queue/ats_overflow.jsonl."""
    return record_overflow_urls(
        [{"source": source, "title": title, "company": company, "url": url, "posted_at": posted_at}],
        queue_path=queue_path,
    ) > 0


def apply_overflow_item(
    page: Any,
    item: dict[str, Any],
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    csv_path: str | Path = "applications.csv",
) -> dict[str, Any]:
    """Route a supported Greenhouse, Lever, Ashby, or Workable overflow item to its ATS driver."""
    url = str(item.get("url") or "").strip()
    ats_type = str(item.get("ats") or classify_ats(url))
    if ats_type == "mygreenhouse":
        ats_type = "greenhouse"
    if ats_type == "other" and "gh_jid=" in url.lower():
        ats_type = "greenhouse"
    title = str(item.get("title") or "")
    company = str(item.get("company") or "")
    _gate = company_guard_reason(company, csv_path, title=title, url=url)
    if _gate:
        return {"status": "skipped", "reason": _gate, "url": url}
    job_profile = dict(profile or {})
    job_profile["resumePath"] = select_resume_for_job(title, job_profile)

    # Candidate-scoped durable reservation: stops two workers from submitting the same
    # posting and never re-claims a job whose submission may have reached the employer.
    candidate_id = str(job_profile.get("candidateId") or job_profile.get("candidate_id") or "").strip()
    job_key = f"ats:{item.get('id') or url}"
    claimed, claim_reason = reservations.claim_for_run(
        candidate_id=candidate_id, job_key=job_key, platform="ats"
    )
    if not claimed:
        return {"status": "skipped", "reason": f"reservation_held: {claim_reason}", "url": url}

    driver = _ATS_DRIVERS.get(ats_type)
    if not driver:
        from core.direct.engine import GENERIC_FALLBACK_ATS

        if ats_type == "other" or ats_type in GENERIC_FALLBACK_ATS:
            # Unknown employer career site or generic-form ATS (BambooHR, Breezy, Recruitee,
            # JazzHR/ApplyToJob, Personio, Jobvite): route through direct-career generic handler.
            try:
                direct_res = apply_direct_job(
                    page=page,
                    job={"external_url": url, "title": title, "company": company},
                    answer_bank=answer_bank,
                    profile=job_profile,
                    send=send,
                    answers_path=answers_path,
                )
                if direct_res.get("status") not in ("skipped",) or not str(direct_res.get("reason", "")).startswith("unsupported_ats_"):
                    if send:
                        try:
                            from core.platforms.ats.human_gate import handle_result

                            direct_res = handle_result(
                                direct_res,
                                page=page,
                                company=company,
                                job_title=title,
                                job_url=url,
                                family=ats_type,
                                item={**item, "id": str(item.get("id") or "")},
                                driver=None,
                                retry_call=None,
                            )
                        except Exception:
                            pass
                    _finish_reservation(candidate_id, job_key, direct_res)
                    return direct_res
            except Exception as exc:
                logger.warning("generic direct apply failed (%s): %s", url, str(exc).splitlines()[0][:120])
        result = {"status": "skipped", "reason": f"unsupported_ats_{ats_type}", "url": url}
        _finish_reservation(candidate_id, job_key, result)
        return result

    try:
        _retry_call = None
        _answers_file = _candidate_answers_path(answers_path)

        def _reload_bank() -> None:
            """Pick up answer-bank edits made while the worker waited for a human."""
            try:
                if _answers_file is not None and _answers_file.is_file():
                    fresh = json.loads(_answers_file.read_text("utf-8"))
                    if isinstance(fresh, dict):
                        answer_bank.update({str(k): str(v) for k, v in fresh.items() if v is not None})
            except Exception:  # noqa: BLE001 - a bank reload must never break a run
                pass

        if send:
            def _retry_call() -> dict[str, Any]:  # re-run the driver once the human cleared a wall
                _reload_bank()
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

        result = driver.apply_to_job(
            page=page,
            job_url=url,
            answer_bank=answer_bank,
            profile=job_profile,
            send=send,
            answers_path=answers_path,
            job_title=title,
            company=company,
        )
        # Human-in-the-loop gate: a blocker a person can fix keeps the tab PROTECTED and
        # pauses this worker until the owner answers (no tab close, no navigation away).
        try:
            from core.platforms.ats.human_gate import handle_result

            result = handle_result(
                result,
                page=page,
                company=company,
                job_title=title,
                job_url=url,
                family=ats_type,
                item={**item, "id": str(item.get("id") or "")},
                driver=driver,
                retry_call=_retry_call,
            )
        except Exception as _hg_exc:  # noqa: BLE001 - the gate must never break a run
            logger.debug("human gate error: %s", type(_hg_exc).__name__)
        _finish_reservation(candidate_id, job_key, result)
        return result
    except Exception as exc:
        _msg = str(exc)
        # A lost page/browser is infrastructure, not an application failure: propagating it
        # lets the caller stop the batch and leave the item pending. Swallowing it here
        # produced ~1,100 "Page.goto: Target page... has been closed" failed rows.
        if page_recovery.is_closed_error(exc):
            reservations.finish_for_run(
                candidate_id=candidate_id, job_key=job_key,
                new_state=reservations.FAILED_RECOVERABLE, reason="page_closed_pre_submit",
            )
            raise
        if any(
            tok in _msg
            for tok in (
                "ERR_NAME_NOT_RESOLVED",
                "ERR_NAME_RESOLUTION_FAILED",
                "ERR_CONNECTION_REFUSED",
                "ERR_CONNECTION_TIMED_OUT",
            )
        ):
            # Dead employer domain — the posting is gone, not the form.  Record a deterministic
            # skip (no retry, row completes) instead of failing and re-trying for days.
            logger.warning("ATS overflow dead domain (%s): %s", url, _msg.splitlines()[0][:120])
            result = {"status": "skipped", "reason": "expired_posting: domain_unreachable", "url": url}
            _finish_reservation(candidate_id, job_key, result)
            return result
        logger.error("ATS overflow apply failed (%s): %s", url, exc)
        result = {"status": "failed", "reason": str(exc), "url": url}
        _finish_reservation(candidate_id, job_key, result)
        return result


def _finish_reservation(candidate_id: str, job_key: str, result: dict[str, Any]) -> None:
    """Record the driver outcome in the durable reservation (best-effort, never raises)."""
    try:
        status = str(result.get("status") or "")
        reason = str(result.get("reason") or "")
        reservations.finish_for_run(
            candidate_id=candidate_id,
            job_key=job_key,
            new_state=reservations.outcome_to_state(status, reason),
            reason=reason,
            evidence=str(result.get("application_id") or ""),
        )
    except Exception:
        pass
