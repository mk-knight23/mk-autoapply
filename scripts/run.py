"""Main orchestrator for MK Auto Apply V2 (parallel threads, resume state, DataDome checkpoints, STOP file)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import CandidateContext, resolve_candidate_context
from core.candidates.context import apply_candidate_preferences
from core.common import company_guard
from core.platforms import builtin, dice, indeed, mygreenhouse, wellfound, ziprecruiter
from core.platforms.ats import linkedin, overflow
from core.common.browser import ensure_chrome_open, get_context, session_is_alive
from core.common.lifecycle import is_ambiguous_outcome
from core.common.locks import acquire_ats_lock as _acquire_ats_lock, pid_alive as _pid_alive  # noqa: F401
from core.common.retry_policy import build_ats_exclusion_set
from core.platforms.wellfound.external_client import WellfoundExternalClient
from core.common.logger import get_logger, get_submitted_job_ids, log_application, log_event, log_health, new_run_id
from core.common.queue_state import QueueState
from core.common.throttle import Throttle
from core.version import __version__ as MK_VERSION
from scripts.scrape.scrape_wellfound import scrape_to_queue

logger = get_logger(__name__)


def load_yaml(path: str) -> dict[str, Any]:
    """Load YAML config file."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with target.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def load_json(path: str) -> dict[str, Any]:
    """Load JSON file if present, otherwise return empty dict."""
    target = Path(path)
    if not target.exists():
        return {}
    with target.open("r", encoding="utf-8") as handle:
        return json.load(handle) or {}


def read_jsonl(path: str) -> list[dict[str, Any]]:
    """Read non-empty JSON objects or raw URL lines from a queue file."""
    target = Path(path)
    if not target.exists():
        return []
    items: list[dict[str, Any]] = []
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    items.append(obj)
                elif isinstance(obj, str):
                    items.append({"url": obj})
            except json.JSONDecodeError:
                items.append({"url": raw})
    return items


def _resolve_cover_letter(wf_cfg: dict[str, Any], company: str, title: str) -> str:
    """Return literal cover letter if configured, or '' so apply_to_job rotates with live startup_name."""
    raw = str(wf_cfg.get("cover_letter") or "").strip()
    if not raw or raw.lower() == "rotate":
        return ""
    return raw


def run_wellfound(
    config: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    queue_path: str = "queue/wellfound.jsonl",
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    target_sent: int | None = None,
    profile: dict[str, Any] | None = None,
    cdp_port: int | None = None,
    stop_file: Path | str | None = None,
) -> dict[str, int]:
    """Process Wellfound queue using persistent Chrome or external curl_cffi client."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    _stop = Path(stop_file) if stop_file else None

    if Path("STOP").exists() or (_stop and _stop.exists()):
        logger.warning("STOP file detected — halting Wellfound runner.")
        print("STOP file detected — halting")
        return counts

    if not throttle.can_apply():
        logger.warning("daily cap reached (%d/%d)", throttle.today_count, throttle.max_per_day)
        print("daily cap reached")
        return counts

    queue_items = read_jsonl(queue_path)
    if not queue_items:
        logger.info("Queue %s is empty; scraping Wellfound first.", queue_path)
        scrape_to_queue(config=config, queue_path=queue_path, profile_dir=profile_dir)
        queue_items = read_jsonl(queue_path)

    wf_cfg = config.get("wellfound") or {}
    cover_letter_only = bool(wf_cfg.get("cover_letter_only", True))
    use_external = bool(wf_cfg.get("use_external_client", False))
    must_contain = [str(k).strip() for k in (wf_cfg.get("title_must_contain") or []) if str(k).strip()]
    kw_pattern = (
        re.compile(r"\b(?:" + "|".join(re.escape(k).replace(r"\ ", r"[- ]") for k in must_contain) + r")\b", re.I)
        if must_contain
        else None
    )

    state = QueueState(queue_state_path)
    completed_ids = state.completed("wellfound") | get_submitted_job_ids("wellfound", csv_path=csv_path)
    prev_cap_failed: set[str] = set()
    if Path(csv_path).exists():
        import csv as _csv
        _perm_prefixes = (
            "red_qualification_blocker",
            "unavailable_offsite_ats",
            "already_applied",
            "ai_assessment_required",
        )
        with Path(csv_path).open("r", encoding="utf-8", newline="") as _fh:
            for _row in _csv.DictReader(_fh):
                if (_row.get("platform") or "").strip().lower() != "wellfound":
                    continue
                _jid = str(_row.get("job_id") or "").strip()
                _st = (_row.get("status") or "").strip().lower()
                _reason = (_row.get("reason") or "").strip()
                if _st == "skipped" and any(_reason.startswith(p) for p in _perm_prefixes):
                    completed_ids.add(_jid)
                elif _st == "failed" and ("does not exist" in _reason.lower() or "http 404" in _reason.lower()):
                    completed_ids.add(_jid)
                elif _st == "failed" and "maximum number of active applications" in _reason.lower():
                    prev_cap_failed.add(_jid)
                elif _st == "skipped" and "active_application_cap" in _reason.lower():
                    prev_cap_failed.add(_jid)
    excluded_set = {str(e).strip().lower() for e in (config.get("_excluded_employers") or []) if str(e).strip()}
    fresh_pending = []
    retry_pending = []
    for item in queue_items:
        _comp_low = str(item.get("company") or "").strip().lower()
        if excluded_set and _comp_low and any(ex in _comp_low for ex in excluded_set):
            continue
        jid = str(item.get("id") or "") or (wellfound.extract_job_id_from_url(str(item.get("url") or "")) or "")
        if not jid or jid in completed_ids:
            continue
        if kw_pattern:
            haystack = f"{item.get('title', '')} {item.get('url', '')}"
            if not kw_pattern.search(haystack):
                continue
        if jid in prev_cap_failed:
            retry_pending.append(item)
        else:
            fresh_pending.append(item)
    pending = fresh_pending + retry_pending

    if limit is not None:
        pending = pending[: max(0, limit)]

    if not pending:
        print("No pending Wellfound jobs in queue.")
        return counts
    dd_cfg = config.get("datadome") or {}
    check_every = max(1, int(dd_cfg.get("check_every_n_applications", 10)))
    dd_keywords = dd_cfg.get("challenge_keywords")

    def _process_items(page: Any, external_client: Any = None) -> None:
        run_id = new_run_id()
        consec_active_cap = 0
        harvested_after_cap = 0
        harvested_links = 0
        already_harvested = state.completed("wellfound_harvested")
        ongoing_cnt = 0
        try:
            ongoing_cnt = wellfound.get_ongoing_applications_count(page, external_client=external_client)
            print(f"[WF] Active Ongoing applications on account: {ongoing_cnt}", flush=True)
        except Exception:
            pass
        cap_threshold = 3 if ongoing_cnt >= 245 else 5
        # At/over Wellfound's 275 active-application cap every submit fails the same way:
        # permit one attempt (in case the cap lifted), then drop into read-only harvesting.
        if ongoing_cnt >= 275:
            cap_threshold = 1
        for idx, item in enumerate(pending):
            if target_sent is not None and counts["submitted"] >= target_sent:
                logger.info("Reached target_sent=%d; stopping batch.", target_sent)
                break

            if Path("STOP").exists():
                log_health("wellfound", "stopped", "STOP file detected")
                print("STOP file detected — halting")
                break

            if not throttle.can_apply():
                logger.warning("daily cap reached (%d/%d)", throttle.today_count, throttle.max_per_day)
                print("daily cap reached")
                break

            url = str(item.get("url") or "").strip()
            job_id = str(item.get("id") or "").strip() or (wellfound.extract_job_id_from_url(url) or "")
            title = str(item.get("title") or f"Job {job_id}")
            company = str(item.get("company") or "")
            if not url:
                url = "https://wellfound.com/jobs"
            if not job_id:
                continue
            if consec_active_cap >= cap_threshold:
                # Account hit Wellfound's active-app limit; inspect up to 200 fresh listings read-only to harvest offsite ATS links.
                # (Done before the company claim so harvested jobs never leave stale claims behind.)
                if job_id in already_harvested:
                    continue
                already_harvested.add(job_id)
                state.mark_completed("wellfound_harvested", job_id)
                try:
                    modal = wellfound.get_application_modal(page, job_id=job_id, external_client=external_client)
                    offsite_url = str(modal.get("offsite_url") or "")
                    if offsite_url:
                        added_ov = overflow.record_overflow_url("wellfound", title, modal.get("startup_name") or company, offsite_url)
                        counts["skipped"] += 1
                        if added_ov:
                            harvested_links += 1
                            print(f"[WF harvest #{harvested_links}] offsite ATS queued: {title} @ {modal.get('startup_name') or company}", flush=True)
                except Exception as _exc:
                    if isinstance(_exc, wellfound.GraphQLHTTPError) and getattr(_exc, "status", 0) in (403, 429) and wellfound.is_security_check_body(getattr(_exc, "body", "")):
                        log_health("wellfound", "security_check", f"harvest blocked: HTTP {_exc.status}")
                        print("[WF] Security check during harvest — pausing Wellfound this run.", flush=True)
                        break
                harvested_after_cap += 1
                if harvested_after_cap >= 200:
                    break
                continue

            _claim_company = company
            _company_reason = company_guard.claim_for_application(
                company, csv_path=csv_path, owner="wellfound", title=title, url=url, job_id=job_id, platform="wellfound"
            )
            if _company_reason:
                counts["skipped"] += 1
                if company_guard.is_block_reason(_company_reason):
                    state.mark_completed("wellfound", job_id)
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="skipped",
                    reason=_company_reason,
                    csv_path=csv_path,
                )
                print(f"[WF skip] {title} @ {company} ({_company_reason})", flush=True)
                continue

            cover = _resolve_cover_letter(wf_cfg, company=company, title=title)
            started_at = time.monotonic()

            result = wellfound.apply_to_job(
                page=page,
                job_id=job_id,
                answer_bank=answers,
                cover=cover,
                send=send,
                answers_path=answers_path,
                external_client=external_client,
                cover_letter_only=cover_letter_only,
                profile=profile,
                csv_path=csv_path,
            )
            elapsed_ms = (time.monotonic() - started_at) * 1000.0
            company = result.get("company") or company
            status = result["status"]
            reason_str = str(result.get("reason") or "")
            if status != "submitted" and not is_ambiguous_outcome(status, reason_str):
                company_guard.release_company(_claim_company, csv_path=csv_path, title=title, url=url, job_id=job_id)
            log_event(
                run_id=run_id,
                platform="wellfound",
                job_id=job_id,
                stage="apply",
                result=status,
                failure_category=reason_str.split(":")[0] if status not in {"submitted", "ready", "dry_run"} else "",
                duration_ms=elapsed_ms,
                detail=reason_str,
            )

            if status == "ready":
                print(f"\n[DRY-RUN] job_id={job_id} ({title} @ {company})")
                print(json.dumps(result["payload"], indent=2))
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="dry_run",
                    reason="dry_run",
                    csv_path=csv_path,
                )
                counts["dry_run"] += 1
            elif status == "submitted":
                consec_active_cap = 0
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="submitted",
                    application_id=result.get("application_id", ""),
                    csv_path=csv_path,
                )
                state.mark_completed("wellfound", job_id)
                throttle.record_apply()
                counts["submitted"] += 1
                print(f"[SUBMITTED #{counts['submitted']}] job_id={job_id} ({title} @ {company}) app_id={result.get('application_id', '')}")
            elif status == "skipped":
                offsite_url = str(result.get("offsite_url") or "")
                # Direct Career Apply: an offsite employer application link is applied on
                # the employer's own page (ATS driver / generic handler) rather than skipped.
                if offsite_url and send and page is not None:
                    try:
                        from core.direct.engine import apply_direct_job, direct_enabled, load_direct_config

                        _dcfg = load_direct_config()
                        if direct_enabled(_dcfg):
                            _gate2 = company_guard.claim_for_application(
                                company, csv_path=csv_path, owner="wellfound-direct",
                                title=title, url=offsite_url, job_id=job_id, platform="wellfound",
                            )
                            if _gate2:
                                log_application(
                                    platform="wellfound", job_id=job_id, title=title, company=company,
                                    url=url, status="skipped", reason=_gate2, csv_path=csv_path,
                                )
                                counts["skipped"] += 1
                                print(f"[WF direct skip] {title} @ {company} ({_gate2})", flush=True)
                                continue
                            _tab = page.context.new_page()
                            try:
                                dres = apply_direct_job(
                                    page=_tab,
                                    job={
                                        "title": title, "company": company,
                                        "external_url": offsite_url, "listing_url": url,
                                        "source": "wellfound", "job_id": job_id,
                                    },
                                    answer_bank=answers, profile=profile if profile is not None else load_json("profile.json"), send=send,
                                    answers_path=answers_path, config=_dcfg,
                                )
                            finally:
                                try:
                                    _tab.close()
                                except Exception:
                                    pass
                            if not (
                                str(dres.get("status") or "") == "skipped"
                                and str(dres.get("reason") or "").startswith(("unsupported_ats_", "career_target_"))
                            ):
                                dst = str(dres.get("status") or "skipped")
                                reason_d = str(dres.get("reason") or "")
                                if dst != "submitted":
                                    company_guard.release_company(company, csv_path=csv_path, title=title, url=offsite_url, job_id=job_id)
                                log_status_wf = "failed" if dst == "failed" else ("submitted" if dst == "submitted" else "skipped")
                                log_application(
                                    platform="wellfound", job_id=job_id, title=title, company=company,
                                    url=url, status=log_status_wf, reason=reason_d,
                                    application_id=str(dres.get("application_id") or ""), csv_path=csv_path,
                                )
                                counts[log_status_wf] = counts.get(log_status_wf, 0) + 1
                                if dst == "submitted":
                                    state.mark_completed("wellfound", job_id)
                                    throttle.record_apply()
                                print(
                                    f"[WF direct] {dst}: {title} @ {company} ats={dres.get('ats')} "
                                    f"{('(' + reason_d + ')') if reason_d else ''}",
                                    flush=True,
                                )
                                continue
                    except Exception as _wfd_exc:
                        logger.warning("wellfound direct apply failed (%s): %s", job_id, str(_wfd_exc).splitlines()[0][:120])
                if offsite_url:
                    overflow.record_overflow_url("wellfound", title, company, offsite_url)
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="skipped",
                    reason=result.get("reason", ""),
                    csv_path=csv_path,
                )
                counts["skipped"] += 1
            elif status == "cap":
                reason = str(result.get("reason", "wellfound_active_application_cap"))
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="skipped",
                    reason=reason,
                    csv_path=csv_path,
                )
                counts["skipped"] += 1
                consec_active_cap += 1
                if consec_active_cap == cap_threshold:
                    log_health("wellfound", "active_cap_reached", reason)
                    print(
                        "Wellfound active-app cap reached — switching to read-only offsite ATS harvest (up to 200 fresh items).",
                        flush=True,
                    )
            elif status == "blocked":
                reason = str(result.get("reason", "wellfound_security_check"))
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="skipped",
                    reason=reason,
                    csv_path=csv_path,
                )
                counts["skipped"] += 1
                log_health("wellfound", "security_check", reason)
                print("[WF] Wellfound security check — pausing this platform run instead of burning the queue.", flush=True)
                break
            else:
                reason = str(result.get("reason", ""))
                log_application(
                    platform="wellfound",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="failed",
                    reason=reason,
                    csv_path=csv_path,
                )
                counts["failed"] += 1
                if "maximum number of active applications" in reason.lower():
                    consec_active_cap += 1
                    if consec_active_cap == cap_threshold:
                        log_health("wellfound", "active_cap_reached", reason)
                        print(
                            "Wellfound active-app cap reached — switching to read-only offsite ATS harvest (up to 200 fresh items) to capture Greenhouse/Lever/Ashby/Workable links.",
                            flush=True,
                        )
                else:
                    consec_active_cap = 0

            # Periodic DataDome challenge checkpoint in headed browser mode
            if page is not None and send and counts["submitted"] > 0 and counts["submitted"] % check_every == 0 and status == "submitted":
                challenged, detail = wellfound.check_datadome_challenge(page, keywords=dd_keywords)
                if challenged:
                    log_health("wellfound", "DATADOME_CHALLENGE", detail)
                    Path("STOP").write_text(f"DataDome challenge: {detail}\n", encoding="utf-8")
                    print(f"DATADOME_CHALLENGE detected — wrote STOP file: {detail}")
                    break
                log_health("wellfound", "checkpoint_ok", detail)

            if idx < len(pending) - 1:
                throttle.wait()

    if use_external:
        ext_client = WellfoundExternalClient("session.json")
        _process_items(page=None, external_client=ext_client)
        return counts

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, tab_domain="wellfound.com") as (_ctx, page):
        if not session_is_alive(page):
            log_health("wellfound", "session_dead", "Run scripts/setup_login.py")
            logger.error("Wellfound session is not authenticated. Run python scripts/setup_login.py first.")
            print("Not logged in to Wellfound. Run: .venv/bin/python scripts/setup_login.py")
            return counts
        log_health("wellfound", "session_ok", page.url)
        _process_items(page=page, external_client=None)

    return counts


def run_linkedin(
    config: dict[str, Any],
    profile: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    driver: str = "extension",
    browser_queue_path: str = "queue/browser.jsonl",
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    cdp_port: int | None = None,
) -> dict[str, int]:
    """Run LinkedIn via extension queue prompt (default) or Python Easy Apply driver."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}

    if driver == "extension":
        items = read_jsonl(browser_queue_path)
        print(
            f"Browser queue has {len(items)} jobs. "
            "Open Chrome with MK extension loaded and click Start in the popup. Press Enter when done."
        )
        input()
        return counts

    if Path("STOP").exists():
        print("STOP file detected — halting")
        return counts

    if not throttle.can_apply():
        print("daily cap reached")
        return counts

    li_cfg = config.get("linkedin") or {}
    keywords = str(li_cfg.get("keywords") or "Software Engineer")
    location = str(li_cfg.get("location") or "Remote")
    max_pages = int(li_cfg.get("max_pages", 5))
    max_session = int(li_cfg.get("max_per_session", 200))
    max_steps = int((config.get("extension") or {}).get("max_steps_per_modal", 10))
    state = QueueState(queue_state_path)
    already_submitted = state.completed("linkedin") | get_submitted_job_ids("linkedin", csv_path=csv_path)

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port) as (_ctx, page):
        job_ids = linkedin.search_easy_apply(page, keywords=keywords, location=location, max_pages=max_pages)
        pending = [jid for jid in job_ids if jid not in already_submitted][:max_session]
        if limit is not None:
            pending = pending[: max(0, limit)]

        for idx, job_id in enumerate(pending):
            if Path("STOP").exists():
                print("STOP file detected — halting")
                break
            if not throttle.can_apply():
                print("daily cap reached")
                break
            res = linkedin.apply_easy_apply(
                page=page,
                job_id=job_id,
                answer_bank=answers,
                profile=profile,
                send=send,
                answers_path=answers_path,
                max_steps=max_steps,
            )
            status = res["status"]
            log_status = "dry_run" if status == "ready" else status
            log_application(
                platform="linkedin",
                job_id=job_id,
                title=f"LinkedIn Job {job_id}",
                company="",
                url=res.get("url", f"https://www.linkedin.com/jobs/view/{job_id}/"),
                status=log_status,
                reason=res.get("reason", ""),
                application_id=res.get("application_id", ""),
                csv_path=csv_path,
            )
            counts[log_status] += 1
            if log_status == "submitted":
                state.mark_completed("linkedin", job_id)
                throttle.record_apply()
            if idx < len(pending) - 1:
                throttle.wait()

    return counts


def run_ziprecruiter(
    config: dict[str, Any],
    profile: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    target_sent: int | None = None,
    cdp_port: int | None = None,
    overflow_queue_path: str = "queue/ats_overflow.jsonl",
) -> dict[str, int]:
    """Search ZipRecruiter and run split-pane 1-Click Apply with throttle, QueueState, and CSV logging."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    if Path("STOP").exists():
        print("STOP file detected — halting")
        return counts
    if not throttle.can_apply():
        print("daily cap reached")
        return counts

    zr_cfg = config.get("ziprecruiter") or {}
    keywords = str(zr_cfg.get("keywords") or "AI Engineer")
    raw_queries = zr_cfg.get("queries")
    queries = [str(q).strip() for q in raw_queries if str(q).strip()] if isinstance(raw_queries, list) else []
    if not queries:
        queries = [keywords]
    location = str(zr_cfg.get("location") or "United States")
    remote_only = bool(zr_cfg.get("remote_only", True))
    quick_apply_only = bool(zr_cfg.get("quick_apply_only", True))
    max_pages = int(zr_cfg.get("max_pages", 20))
    state = QueueState(queue_state_path)
    already = state.completed("ziprecruiter") | get_submitted_job_ids("ziprecruiter", csv_path=csv_path)
    if Path(csv_path).exists():
        import csv as _csv
        with Path(csv_path).open("r", encoding="utf-8", newline="") as _fh:
            for _row in _csv.DictReader(_fh):
                if (_row.get("platform") or "").strip().lower() != "ziprecruiter":
                    continue
                _jid = str(_row.get("job_id") or "").strip()
                _st = (_row.get("status") or "").strip().lower()
                _rsn = (_row.get("reason") or "").strip().lower()
                if _st == "submitted":
                    already.add(_jid)
                    already.add(ziprecruiter._job_dedupe_key(_row.get("title") or "", _row.get("company") or ""))
                elif _st == "skipped" and (
                    _rsn.startswith(("already_applied", "unavailable_offsite_ats"))
                    or any(g in _rsn for g in ("onsite", "on site", "hybrid", "metro area", "do you live in", "reside in"))
                ):
                    already.add(_jid)

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, tab_domain="ziprecruiter.com") as (ctx, page):
        zr_page = next((p for p in ctx.pages if "ziprecruiter.com" in (p.url or "")), page)

        def _on_result(item: dict[str, Any]) -> None:
            status = str(item.get("status") or "failed")
            job_id = str(item.get("job_id") or "")
            title = str(item.get("title") or "")
            company = str(item.get("company") or "")
            offsite_url = str(item.get("offsite_url") or "")
            if offsite_url:
                overflow.record_overflow_url("ziprecruiter", title, company, offsite_url, queue_path=overflow_queue_path)
            log_application(
                platform="ziprecruiter",
                job_id=job_id,
                title=title,
                company=company,
                url=str(item.get("url") or ""),
                status=status,
                reason=str(item.get("reason") or ""),
                application_id=str(item.get("application_id") or ""),
                csv_path=csv_path,
            )
            counts[status] = counts.get(status, 0) + 1
            if status != "submitted" and not is_ambiguous_outcome(status, str(item.get("reason") or "")):
                company_guard.release_company(company, csv_path=csv_path, title=title, url=str(item.get("url") or ""), job_id=job_id)
            if status == "submitted" or is_ambiguous_outcome(status, str(item.get("reason") or "")):
                state.mark_completed("ziprecruiter", job_id)
            if status == "submitted":
                throttle.record_apply()
            target_str = f"/{target_sent}" if target_sent else ""
            print(
                f"[ZR sent={counts['submitted']}{target_str} skip={counts['skipped']} dry={counts['dry_run']}] "
                f"{status}: {item.get('title', '')} @ {item.get('company', '')} "
                f"{('(' + item.get('reason', '') + ')') if item.get('reason') else ''}",
                flush=True,
            )

        res = ziprecruiter.apply_from_search_pages(
            page=zr_page,
            keywords_list=queries,
            location=location,
            remote_only=remote_only,
            quick_apply_only=quick_apply_only,
            max_pages=max_pages,
            answer_bank=answers,
            profile=profile,
            send=send,
            answers_path=answers_path,
            already_ids=already,
            limit=limit,
            target_sent=target_sent,
            stop_check=lambda: Path("STOP").exists() or not throttle.can_apply(),
            on_result=_on_result,
            wait_fn=throttle.wait,
            csv_path=csv_path,
        )
        if res.get("blocked"):
            log_health("ziprecruiter", "blocked_cloudflare", f"Halted on {res['blocked']}")
            print(f"HALTED: ZipRecruiter {res['blocked']} detected — please complete verification manually.", flush=True)

    return counts


def run_ats(
    config: dict[str, Any],
    profile: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    queue_path: str = "queue/ats_overflow.jsonl",
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    target_sent: int | None = None,
    cdp_port: int | None = None,
) -> dict[str, int]:
    """Process queued offsite Greenhouse/Lever ATS URLs with throttle and CSV logging."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "submission_unknown": 0}
    run_id = new_run_id()
    if not _acquire_ats_lock():
        return counts
    if Path("STOP").exists():
        print("STOP file detected — halting")
        return counts
    if not throttle.can_apply():
        print("daily cap reached")
        return counts

    items = read_jsonl(queue_path)
    if not items:
        print(f"No overflow ATS items in {queue_path}.")
        return counts

    state = QueueState(queue_state_path)
    already = (
        state.completed("ats")
        | get_submitted_job_ids("ats", csv_path=csv_path)
        | build_ats_exclusion_set(csv_path, answers=answers, profile=profile)
    )

    pending: list[dict[str, Any]] = []
    for item in items:
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        raw_ats = str(item.get("ats") or "").strip().lower()
        ats_kind = overflow.classify_ats(url) if raw_ats in ("", "other") else raw_ats
        if ats_kind not in ("greenhouse", "lever", "ashby", "workable", "teamtailor"):
            continue
        _excluded = {str(e).strip().lower() for e in (config.get("_excluded_employers") or []) if str(e).strip()}
        _comp_low = str(item.get("company") or "").strip().lower()
        if _excluded and _comp_low and any(ex in _comp_low for ex in _excluded):
            continue
        job_id = str(item.get("id") or hashlib.sha1(url.encode("utf-8"), usedforsecurity=False).hexdigest()[:16])
        if job_id in already:
            continue
        item_copy = dict(item)
        item_copy["id"] = job_id
        item_copy["ats"] = ats_kind
        pending.append(item_copy)

    from collections import defaultdict, deque

    buckets: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
    other_bucket: list[dict[str, Any]] = []
    for entry in pending:
        src = str(entry.get("source") or "")
        if any(src.startswith(p) for p in ("ashby_api:", "lever_api:", "boards_api:")):
            buckets[src].append(entry)
        else:
            other_bucket.append(entry)

    interleaved: list[dict[str, Any]] = []
    while any(buckets.values()):
        for key in list(buckets.keys()):
            if buckets[key]:
                interleaved.append(buckets[key].popleft())
    interleaved.extend(other_bucket)
    pending = interleaved

    if not pending:
        print("All supported Greenhouse/Lever/Ashby/Workable overflow ATS items are already completed.")
        return counts

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, new_tab=True) as (_ctx, ats_page):
        processed = 0
        for item in pending:
            if Path("STOP").exists():
                print("STOP file detected — halting")
                break
            if limit is not None and processed >= limit:
                break
            if target_sent is not None and counts["submitted"] >= target_sent:
                break
            if not throttle.can_apply():
                print("daily cap reached")
                break

            job_id = str(item["id"])
            title = str(item.get("title") or "")
            company = str(item.get("company") or "")
            url = str(item["url"])

            _company_reason = company_guard.claim_for_application(
                company, csv_path=csv_path, owner="ats", title=title, url=url, job_id=job_id, platform="ats"
            )
            if _company_reason:
                counts["skipped"] += 1
                if company_guard.is_block_reason(_company_reason):
                    state.mark_completed("ats", job_id)
                log_application(
                    platform="ats",
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status="skipped",
                    reason=_company_reason,
                    csv_path=csv_path,
                )
                print(f"[ATS skip] {title} @ {company} ({_company_reason})", flush=True)
                continue

            throttle.wait()
            started_at = time.monotonic()
            try:
                res = overflow.apply_overflow_item(
                    page=ats_page,
                    item=item,
                    answer_bank=answers,
                    profile=profile,
                    send=send,
                    answers_path=answers_path,
                    csv_path=csv_path,
                )
            except Exception as _exc:
                _msg = str(_exc)
                if "has been closed" in _msg or "TargetClosedError" in _msg or "Target page" in _msg:
                    # The shared Chrome disappeared (manual close, crash). Nothing was
                    # submitted for this vacancy, so leave it pending and stop the run
                    # instead of marking every remaining vacancy failed (76 bogus
                    # failures were logged this way when the browser was closed once).
                    print(
                        f"[ATS] shared browser closed mid-run at {title} @ {company}; "
                        f"stopping — remaining {len(pending) - processed} vacancy(ies) stay pending (no submission was made)",
                        flush=True,
                    )
                    break
                res = {"status": "failed", "reason": f"exception:{_msg.splitlines()[0][:120]}", "url": url}
            elapsed_ms = (time.monotonic() - started_at) * 1000.0
            processed += 1
            status = str(res.get("status") or "failed")
            reason = str(res.get("reason") or "")
            csv_status = "skipped" if status == "blocked" else status
            log_application(
                platform="ats",
                job_id=job_id,
                title=title,
                company=company,
                url=url,
                status=csv_status,
                reason=reason,
                csv_path=csv_path,
            )
            log_event(
                run_id=run_id,
                platform="ats",
                job_id=job_id,
                stage="apply",
                result=status,
                failure_category=reason.split(":")[0] if status not in {"submitted", "dry_run", "ready"} else "",
                duration_ms=elapsed_ms,
                detail=reason,
            )
            counts[status] = counts.get(status, 0) + 1
            if status != "submitted" and not is_ambiguous_outcome(status, reason):
                company_guard.release_company(company, csv_path=csv_path, title=title, url=url, job_id=job_id)
            if status == "blocked":
                log_health("ats", reason, f"Blocked on {url}")
            if status == "submitted":
                state.mark_completed("ats", job_id)
                throttle.record_apply()
            elif is_ambiguous_outcome(status, reason):
                # The submit click may already have landed; retrying risks a duplicate
                # application — exclude permanently until reconciled.
                state.mark_completed("ats", job_id)
            print(
                f"[ATS sent={counts['submitted']} skip={counts['skipped']} dry={counts['dry_run']}] "
                f"{status}: {title} @ {company} {('(' + reason + ')') if reason else ''}",
                flush=True,
            )

    return counts


def run_indeed(
    config: dict[str, Any],
    profile: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    target_sent: int | None = None,
    assisted: bool = False,
    cdp_port: int | None = None,
    overflow_queue_path: str = "queue/ats_overflow.jsonl",
) -> dict[str, int]:
    """Search Indeed and run split-pane SmartApply with throttle, QueueState, and CSV logging."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    if Path("STOP").exists():
        print("STOP file detected — halting")
        return counts
    if not throttle.can_apply():
        print("daily cap reached")
        return counts

    in_cfg = config.get("indeed") or {}
    keywords = str(in_cfg.get("keywords") or "AI Engineer")
    raw_queries = in_cfg.get("queries")
    queries = [str(q).strip() for q in raw_queries if str(q).strip()] if isinstance(raw_queries, list) else []
    if not queries:
        queries = [keywords]
    location = str(in_cfg.get("location") or "Remote")
    easily_apply_only = bool(in_cfg.get("easily_apply_only", True))
    fromage = in_cfg.get("fromage")
    base_url = str(in_cfg.get("base_url") or "https://www.indeed.com")
    max_pages = int(in_cfg.get("max_pages", 10))
    title_keywords = (config.get("wellfound") or {}).get("title_must_contain")

    state = QueueState(queue_state_path)
    already = state.completed("indeed") | get_submitted_job_ids("indeed", csv_path=csv_path)
    if Path(csv_path).exists():
        import csv as _csv
        with Path(csv_path).open("r", encoding="utf-8", newline="") as _fh:
            for _row in _csv.DictReader(_fh):
                if (_row.get("platform") or "").strip().lower() == "indeed" and _row.get("status") == "submitted":
                    already.add(indeed._job_dedupe_key(_row.get("title") or "", _row.get("company") or ""))

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, tab_domain="indeed.com") as (_ctx, in_page):
        def _on_result(item: dict[str, Any]) -> None:
            status = str(item.get("status") or "failed")
            job_id = str(item.get("job_id") or "")
            title = str(item.get("title") or "")
            company = str(item.get("company") or "")
            offsite_url = str(item.get("offsite_url") or "")
            if offsite_url:
                overflow.record_overflow_url("indeed", title, company, offsite_url, queue_path=overflow_queue_path)
            log_application(
                platform="indeed",
                job_id=job_id,
                title=title,
                company=company,
                url=str(item.get("url") or ""),
                status=status,
                reason=str(item.get("reason") or ""),
                application_id=str(item.get("application_id") or ""),
                csv_path=csv_path,
            )
            counts[status] = counts.get(status, 0) + 1
            reason_str = str(item.get("reason") or "")
            if status != "submitted" and not is_ambiguous_outcome(status, reason_str):
                company_guard.release_company(company, csv_path=csv_path, title=title, url=str(item.get("url") or ""), job_id=job_id)
            if status == "submitted" or is_ambiguous_outcome(status, reason_str):
                state.mark_completed("indeed", job_id)
            if status == "submitted":
                throttle.record_apply()
            target_str = f"/{target_sent}" if target_sent else ""
            print(
                f"[IN sent={counts['submitted']}{target_str} skip={counts['skipped']} dry={counts['dry_run']}] "
                f"{status}: {title} @ {company} {('(' + item.get('reason', '') + ')') if item.get('reason') else ''}",
                flush=True,
            )

        res = indeed.apply_from_search_pages(
            page=in_page,
            keywords_list=queries,
            location=location,
            easily_apply_only=easily_apply_only,
            fromage=int(fromage) if fromage else None,
            base_url=base_url,
            max_pages=max_pages,
            answer_bank=answers,
            profile=profile,
            send=send or assisted,
            assisted=assisted,
            answers_path=answers_path,
            already_ids=already,
            limit=limit,
            target_sent=target_sent,
            title_keywords=title_keywords if isinstance(title_keywords, list) else None,
            stop_check=lambda: Path("STOP").exists() or not throttle.can_apply(),
            on_result=_on_result,
            wait_fn=throttle.wait,
            csv_path=csv_path,
        )
        if res.get("blocked"):
            reason = str(res["blocked"])
            log_health("indeed", f"blocked_{reason}", f"Halted on {reason}")
            print(f"HALTED: Indeed {reason} detected — complete login/verification manually via setup_login.py --platform indeed.", flush=True)

    return counts


def _run_card_board(
    platform_name: str,
    driver_mod: Any,
    config: dict[str, Any],
    profile: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    target_sent: int | None = None,
    cdp_port: int | None = None,
) -> dict[str, int]:
    """Shared card-search + apply loop for card-based boards (Dice, BuiltIn)."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "blocked": 0}
    if Path("STOP").exists():
        print("STOP file detected — halting")
        return counts
    if not throttle.can_apply():
        print("daily cap reached")
        return counts

    p_cfg = config.get(platform_name) or {}
    raw_queries = p_cfg.get("queries")
    queries = [str(q).strip() for q in raw_queries if str(q).strip()] if isinstance(raw_queries, list) else []
    if not queries:
        queries = [str(p_cfg.get("keywords") or "AI Engineer")]
    remote_only = bool(p_cfg.get("remote_only", True))
    easy_apply_only = bool(p_cfg.get("easy_apply_only", True))
    max_pages = int(p_cfg.get("max_pages", 5))
    title_keywords = (config.get("wellfound") or {}).get("title_must_contain") or []

    state = QueueState(queue_state_path)
    already = state.completed(platform_name) | get_submitted_job_ids(platform_name, csv_path=csv_path)
    processed = 0

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, tab_domain=f"{platform_name}.com") as (_ctx, page):
        halted = False
        for query in queries:
            if halted:
                break
            for page_num in range(1, max_pages + 1):
                if halted or Path("STOP").exists() or not throttle.can_apply():
                    halted = True
                    break
                if limit is not None and processed >= limit:
                    halted = True
                    break
                if target_sent is not None and counts["submitted"] >= target_sent:
                    halted = True
                    break

                url_kwargs: dict[str, Any] = {"keywords": query, "remote_only": remote_only, "page_num": page_num}
                if platform_name == "dice":
                    url_kwargs["easy_apply_only"] = easy_apply_only
                search_url = driver_mod.build_search_url(**url_kwargs)
                page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1500)

                if driver_mod.is_blocked(page):
                    log_health(platform_name, "blocked_captcha", f"Captcha challenge on {search_url}")
                    print(f"HALTED: {platform_name} challenge detected — resolve manually.", flush=True)
                    halted = True
                    break

                cards = driver_mod.extract_job_cards(page)
                if not cards:
                    break

                for card in cards:
                    if Path("STOP").exists() or not throttle.can_apply():
                        halted = True
                        break
                    if limit is not None and processed >= limit:
                        halted = True
                        break
                    if target_sent is not None and counts["submitted"] >= target_sent:
                        halted = True
                        break

                    job_id = str(card.get("id") or "")
                    title = str(card.get("title") or "")
                    company = str(card.get("company") or "")
                    job_url = str(card.get("url") or "")
                    if not job_id or job_id in already:
                        continue
                    already.add(job_id)

                    _company_reason = company_guard.claim_for_application(
                        company, csv_path=csv_path, owner=platform_name, title=title, url=job_url,
                        job_id=job_id, platform=platform_name,
                    )
                    if _company_reason:
                        if company_guard.is_block_reason(_company_reason):
                            state.mark_completed(platform_name, job_id)
                        log_application(
                            platform=platform_name,
                            job_id=job_id,
                            title=title,
                            company=company,
                            url=job_url,
                            status="skipped",
                            reason=_company_reason,
                            csv_path=csv_path,
                        )
                        counts["skipped"] += 1
                        print(f"[{platform_name.upper()} skip] {title} @ {company} ({_company_reason})", flush=True)
                        continue

                    if title_keywords and not _matches_title_keywords(title, [str(k) for k in title_keywords]):
                        continue

                    throttle.wait()
                    res = driver_mod.apply_to_job(
                        page=page,
                        job=card,
                        answer_bank=answers,
                        profile=profile,
                        send=send,
                        answers_path=answers_path,
                    )
                    processed += 1
                    status = str(res.get("status") or "failed")
                    reason = str(res.get("reason") or "")
                    csv_status = "skipped" if status == "blocked" else status
                    log_application(
                        platform=platform_name,
                        job_id=job_id,
                        title=title,
                        company=company,
                        url=job_url,
                        status=csv_status,
                        reason=reason,
                        csv_path=csv_path,
                    )
                    counts[status] = counts.get(status, 0) + 1
                    if status != "submitted" and not is_ambiguous_outcome(status, reason):
                        company_guard.release_company(company, csv_path=csv_path, title=title, url=job_url, job_id=job_id)
                    if status == "submitted" or is_ambiguous_outcome(status, reason):
                        state.mark_completed(platform_name, job_id)
                    if status == "submitted":
                        throttle.record_apply()
                    print(
                        f"[{platform_name.upper()} sent={counts['submitted']} skip={counts['skipped']} dry={counts['dry_run']}] "
                        f"{status}: {title} @ {company} {('(' + reason + ')') if reason else ''}",
                        flush=True,
                    )
                    if status == "blocked" and reason in {"needs_login", "captcha_challenge"}:
                        log_health(platform_name, reason, f"Halted on {reason}")
                        print(f"HALTED: {platform_name} {reason} — run setup_login.py --platform {platform_name}.", flush=True)
                        halted = True
                        break

    return counts


def run_dice(**kwargs: Any) -> dict[str, int]:
    """Run Dice Remote Easy Apply search and submission."""
    return _run_card_board("dice", dice, **kwargs)


def run_builtin(**kwargs: Any) -> dict[str, int]:
    """Run BuiltIn Remote AI search and external ATS capture."""
    return _run_card_board("builtin", builtin, **kwargs)


def run_mygreenhouse(
    config: dict[str, Any],
    profile: dict[str, Any],
    answers: dict[str, str],
    throttle: Throttle,
    send: bool,
    limit: int | None,
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile_dir: str = "./user_data",
    queue_state_path: str = "queue_state.json",
    target_sent: int | None = None,
    cdp_port: int | None = None,
) -> dict[str, int]:
    """Run MyGreenhouse AI job search, profile-assisted #application-form filling, and live submission."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "blocked": 0}
    if Path("STOP").exists():
        print("STOP file detected — halting")
        return counts
    if not throttle.can_apply():
        print("daily cap reached")
        return counts

    mg_cfg = config.get("mygreenhouse") or {}
    base_url = str(mg_cfg.get("base_url") or "https://my.greenhouse.io")
    raw_queries = mg_cfg.get("queries")
    queries = [str(q).strip() for q in raw_queries if str(q).strip()] if isinstance(raw_queries, list) else []
    if not queries:
        queries = [str(mg_cfg.get("keywords") or "AI Engineer")]
    work_type = str(mg_cfg.get("work_type") or "remote")
    include_all_after = bool(mg_cfg.get("include_all_work_types_after_remote", True))
    location = str(mg_cfg.get("location") or "")
    max_pages = int(mg_cfg.get("max_pages", 10))
    title_keywords = list((config.get("wellfound") or {}).get("title_must_contain") or []) + [
        "forward deployed",
        "rag",
        "mlops",
        "vector",
        "software engineer ai",
    ]

    state = QueueState(queue_state_path)
    already = state.completed("mygreenhouse") | get_submitted_job_ids("mygreenhouse", csv_path=csv_path)
    if Path(csv_path).exists():
        import csv as _csv
        with Path(csv_path).open("r", encoding="utf-8", newline="") as _fh:
            for _row in _csv.DictReader(_fh):
                if (_row.get("platform") or "").strip().lower() == "mygreenhouse" and _row.get("status") == "skipped":
                    _rsn = (_row.get("reason") or "").lower()
                    if _rsn.startswith(("already_applied", "job_closed", "no_apply_button", "unavailable_offsite_ats")) or any(
                        g in _rsn for g in ("working location", "clearance", "citizenship", "montreal or toronto")
                    ):
                        already.add(str(_row.get("job_id") or "").strip())
    work_type_passes = [work_type] + ([""] if work_type and include_all_after else [])
    processed = 0

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, tab_domain="greenhouse.io") as (ctx, work_page):
        halted = False
        for wt in work_type_passes:
            if halted:
                break
            for query in queries:
                if halted:
                    break
                for page_num in range(1, max_pages + 1):
                    if halted or Path("STOP").exists() or not throttle.can_apply():
                        halted = True
                        break
                    if limit is not None and processed >= limit:
                        halted = True
                        break
                    if target_sent is not None and counts["submitted"] >= target_sent:
                        halted = True
                        break

                    search_url = mygreenhouse.build_search_url(
                        keywords=query,
                        work_type=wt,
                        location=location,
                        page_num=page_num,
                        base_url=base_url,
                    )
                    nav_ok = False
                    for _attempt in range(2):
                        try:
                            work_page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                            nav_ok = True
                            break
                        except Exception as exc:
                            logger.warning("MyGreenhouse search nav error (%s): %s", search_url, str(exc).splitlines()[0])
                            work_page.wait_for_timeout(1200)
                    if not nav_ok:
                        continue
                    work_page.wait_for_timeout(850)

                    if mygreenhouse.is_blocked(work_page):
                        log_health("mygreenhouse", "blocked_captcha", f"Captcha challenge on {search_url}")
                        print("HALTED: MyGreenhouse challenge detected — resolve manually.", flush=True)
                        halted = True
                        break
                    if not mygreenhouse.is_logged_in(work_page):
                        log_health("mygreenhouse", "needs_login", "Session signed out on my.greenhouse.io")
                        print("HALTED: MyGreenhouse sign-in required — run setup_mygreenhouse_profile.py.", flush=True)
                        halted = True
                        break

                    cards = mygreenhouse.extract_job_cards(work_page, scroll_batches=0)
                    if not cards:
                        break

                    for card in cards:
                        if Path("STOP").exists() or not throttle.can_apply():
                            halted = True
                            break
                        if limit is not None and processed >= limit:
                            halted = True
                            break
                        if target_sent is not None and counts["submitted"] >= target_sent:
                            halted = True
                            break

                        job_id = str(card.get("id") or "")
                        title = str(card.get("title") or "")
                        company = str(card.get("company") or "")
                        job_url = str(card.get("url") or "")
                        norm_company = re.sub(r"\s*\([^)]*\)$", "", company.lower()).strip()
                        dedupe_id = f"{re.sub(r'\s+', ' ', title.lower())}|{norm_company}"
                        if not job_id or job_id in already or dedupe_id in already:
                            continue
                        already.add(job_id)
                        already.add(dedupe_id)

                        _company_reason = company_guard.claim_for_application(
                            company, csv_path=csv_path, owner="mygreenhouse", title=title, url=job_url,
                            job_id=job_id, platform="mygreenhouse",
                        )
                        if _company_reason:
                            if company_guard.is_block_reason(_company_reason):
                                state.mark_completed("mygreenhouse", job_id)
                            log_application(
                                platform="mygreenhouse",
                                job_id=job_id,
                                title=title,
                                company=company,
                                url=job_url,
                                status="skipped",
                                reason=_company_reason,
                                csv_path=csv_path,
                            )
                            counts["skipped"] += 1
                            print(f"[MG skip] {title} @ {company} ({_company_reason})", flush=True)
                            continue

                        if title_keywords and not _matches_title_keywords(title, title_keywords):
                            continue

                        throttle.wait()
                        res = mygreenhouse.apply_to_job(
                            page=work_page,
                            job=card,
                            answer_bank=answers,
                            profile=profile,
                            send=send,
                            answers_path=answers_path,
                            csv_path=csv_path,
                        )
                        processed += 1
                        status = str(res.get("status") or "failed")
                        reason = str(res.get("reason") or "")
                        csv_status = "skipped" if status == "blocked" else status
                        log_application(
                            platform="mygreenhouse",
                            job_id=job_id,
                            title=title,
                            company=company,
                            url=job_url,
                            status=csv_status,
                            reason=reason,
                            csv_path=csv_path,
                        )
                        counts[status] = counts.get(status, 0) + 1
                        if status != "submitted" and not is_ambiguous_outcome(status, reason):
                            company_guard.release_company(company, csv_path=csv_path, title=title, url=job_url, job_id=job_id)
                        if status == "submitted" or is_ambiguous_outcome(status, reason):
                            state.mark_completed("mygreenhouse", job_id)
                        if status == "submitted":
                            throttle.record_apply()
                        print(
                            f"[MG sent={counts['submitted']} skip={counts['skipped']} fail={counts['failed']} dry={counts['dry_run']}] "
                            f"{status}: {title} @ {company} {('(' + reason + ')') if reason else ''}",
                            flush=True,
                        )
                        if status == "blocked" and reason in {"needs_login", "captcha_challenge", "captcha_after_submit"}:
                            log_health("mygreenhouse", reason, f"Halted on {reason}")
                            print(f"HALTED: MyGreenhouse {reason} — resolve manually in Chrome.", flush=True)
                            halted = True
                            break
    return counts


def run_aggregator(
    config: dict[str, Any],
    portal: str,
    profile_dir: str = "./user_data",
    queue_dir: str = "queue",
    cdp_port: int | None = None,
) -> dict[str, int]:
    """Discovery-only run for Glassdoor / SimplyHired across their country entries.

    Both portals route the real application elsewhere: Glassdoor Easy Apply needs a
    connected Indeed account, and SimplyHired's One Touch Apply is Indeed underneath.
    Submitting through either would mean automating Indeed Apply, which their terms
    forbid — so this records listings and their true destination instead, and the
    employer-ATS drivers do the applying.
    """
    from core.platforms.aggregator import driver as agg

    cfg = (config.get("portals") or {}).get(portal) or {}
    keywords = str(cfg.get("keywords") or "AI Engineer")
    max_pages = int(cfg.get("max_pages", 1) or 1)
    entries = cfg.get("entries") or []
    counts = {"discovered": 0, "queued": 0}
    if not entries:
        print(f"[{portal}] no country entries configured under portals.{portal}.entries", flush=True)
        return counts

    with get_context(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True) as (_ctx, page):
        for entry in entries:
            cc = str(entry.get("country") or "").upper()
            loc = str(entry.get("location") or "")
            try:
                recs = agg.discover(page, portal, cc, keywords, loc, max_pages)
            except Exception as exc:
                print(f"[{portal}:{cc}] discovery failed: {str(exc).splitlines()[0][:120]}", flush=True)
                continue
            added = agg.append_queue(recs, str(Path(queue_dir) / f"portal_{portal}_{cc.lower()}.jsonl"))
            counts["discovered"] += len(recs)
            counts["queued"] += added
            print(f"[{portal}:{cc}] discovered={len(recs)} queued={added}", flush=True)
    return counts


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for the main orchestrator."""
    parser = argparse.ArgumentParser(description="MK Auto Apply mass-application orchestrator.")
    parser.add_argument("--version", action="version", version=f"MK AutoApply {MK_VERSION}")
    parser.add_argument(
        "--platform",
        default="wellfound",
        help="Target platform(s), comma-separated or 'all' (wellfound,ziprecruiter,mygreenhouse,indeed,dice,builtin,linkedin,ats).",
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help="Actually submit applications. Without --send, runs in dry-run mode.",
    )
    parser.add_argument(
        "--region",
        default=None,
        help=(
            "Country code for regional portals (IN, AE, SG, GB, CA, US, NZ, FR). Selects the "
            "matching indeed_regions entry so the run uses that market's host and location."
        ),
    )
    parser.add_argument(
        "--assisted",
        action="store_true",
        help=(
            "Fill the whole application, then stop at the Submit button and keep the tab "
            "open for a human to review and click. Used for Indeed, whose terms forbid "
            "unattended automated applying."
        ),
    )
    parser.add_argument(
        "--candidate",
        default="MK-0001",
        help="Candidate ID from multi-candidate registry (default: MK-0001).",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Private multi-candidate data directory (default: MK_DATA_DIR or ../mk-autoapply-data).",
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to config.yaml (default: config.yaml).",
    )
    parser.add_argument(
        "--limit",
        "--max",
        dest="limit",
        type=int,
        default=None,
        help="Optional max number of jobs to process in this run.",
    )
    parser.add_argument(
        "--target-sent",
        type=int,
        default=None,
        help="Stop after this many submitted applications (ignoring skipped jobs).",
    )
    parser.add_argument(
        "--linkedin-driver",
        choices=["extension", "python"],
        default="extension",
        help="LinkedIn mode: extension queue handoff (default) or python Easy Apply driver.",
    )
    parser.add_argument(
        "--skip-profile-check",
        action="store_true",
        help="Bypass the profile-first gate (not recommended: applies without verifying the platform profile).",
    )
    parser.add_argument(
        "--profile-only",
        action="store_true",
        help="Verify (and with --send, populate) the selected platforms' profiles, then exit without applying.",
    )
    args = parser.parse_args()
    valid = {"wellfound", "ziprecruiter", "mygreenhouse", "indeed", "dice", "builtin", "linkedin", "ats", "glassdoor", "simplyhired", "hiringcafe", "all"}
    chosen = [p.strip().lower() for p in str(args.platform).split(",") if p.strip()]
    if not chosen or any(p not in valid for p in chosen):
        parser.error(f"Invalid --platform '{args.platform}'. Choose from {sorted(valid)} or comma-separated list.")
    args.platforms = chosen
    return args


def _matches_title_keywords(title: str, keywords: list[str]) -> bool:
    low = (title or "").lower()
    for kw in keywords:
        term = str(kw).strip().lower()
        if not term:
            continue
        if len(term) <= 4 and term.isalpha():
            if re.search(rf"\b{re.escape(term)}\b", low):
                return True
        elif term in low:
            return True
    return False


def main() -> int:
    """Orchestrate candidate resolution, config loading, execution, throttling, and summary output."""
    args = parse_args()
    base_root = Path.cwd()
    ctx: CandidateContext = resolve_candidate_context(
        getattr(args, "candidate", "MK-0001"),
        repo_root=base_root,
        data_dir=getattr(args, "data_dir", None),
    )
    os.environ["MK_EVIDENCE_DIR"] = str(ctx.evidence_dir)
    if ctx.cdp_port:
        os.environ["MK_CDP_PORT"] = str(ctx.cdp_port)

    if ctx.is_stopped(base_root):
        print(f"STOP active for candidate {ctx.candidate_id} — halting.")
        return 0

    allowed, gate_reason = ctx.can_submit(send=bool(args.send))
    if not allowed:
        print(
            f"[candidate-gate] {ctx.candidate_id}: live --send blocked ({gate_reason}). "
            "Run without --send for dry-run / preparation mode.",
            flush=True,
        )
        return 2

    selected = list(getattr(args, "platforms", [args.platform]))
    if "all" in selected:
        selected = ["wellfound", "ziprecruiter", "mygreenhouse", "ats", "indeed", "dice", "builtin"]

    base_config = load_yaml(args.config)
    prefs = ctx.load_preferences()
    config, selected, excluded_employers = apply_candidate_preferences(base_config, prefs, selected)
    if not selected:
        print(f"[candidate-prefs] {ctx.candidate_id}: all requested platforms excluded by candidate preferences.")
        return 0
    if excluded_employers:
        config.setdefault("_excluded_employers", sorted(excluded_employers))

    # Regional override: one driver, eight markets. The application engine is identical;
    # only the host, search location and legal phrasing change.
    if getattr(args, "region", None):
        cc = str(args.region).strip().upper()
        entry = next(
            (e for e in (config.get("indeed_regions") or [])
             if str(e.get("country") or "").upper() == cc),
            None,
        )
        if not entry:
            parser_error = f"Unknown region '{args.region}'. Configure it under indeed_regions in config.yaml."
            raise SystemExit(parser_error)
        config.setdefault("indeed", {})
        config["indeed"]["base_url"] = str(entry.get("base_url") or config["indeed"].get("base_url") or "")
        if entry.get("location"):
            config["indeed"]["location"] = str(entry["location"])
        print(f"[region] {cc}: {config['indeed']['base_url']} location={config['indeed'].get('location')}", flush=True)
    profile = ctx.load_profile()
    answers = ctx.load_answers()

    # ---- Profile-first gate -------------------------------------------------
    # Every platform with a candidate profile must have that profile verified
    # complete (and populated when --send is on) before applications run.
    from core.profile.gate import ensure_platform_profile as _ensure_profile

    _profile_status_file = str(ctx.logs_dir / "profile_status.json")
    _bdir_gate = str(ctx.browser_data_dir)
    if getattr(args, "profile_only", False):
        _rc = 0
        for _p in selected:
            _st = _ensure_profile(
                _p,
                profile=profile,
                answers=answers,
                profile_dir=_bdir_gate,
                port=ctx.cdp_port,
                status_path=_profile_status_file,
                send=args.send,
                allow_populate=True,
            )
            print(f"[profile-only] {_st.summary()}", flush=True)
            if not _st.ready():
                _rc = 1
        return _rc

    if not getattr(args, "skip_profile_check", False):
        _blocked: list[str] = []
        for _p in selected:
            _st = _ensure_profile(
                _p,
                profile=profile,
                answers=answers,
                profile_dir=_bdir_gate,
                port=ctx.cdp_port,
                status_path=_profile_status_file,
                send=args.send,
                allow_populate=True,
            )
            if _st.status == "not_applicable":
                continue
            if not _st.ready():
                print(f"[profile-gate] {_p}: {_st.status} — platform skipped ({_st.summary()})", flush=True)
                _blocked.append(_p)
            else:
                print(f"[profile-gate] {_p}: ready", flush=True)
        if _blocked:
            selected = [p for p in selected if p not in _blocked]
            if not selected:
                print(
                    "Profile gate blocked every selected platform. Run scripts/ops/profile_setup.py --send first "
                    "(or pass --skip-profile-check to bypass).",
                    flush=True,
                )
                return 1
            args.platforms = selected

    throttle_specs: dict[str, tuple[str, str, float, float, int, int | None]] = {
        "wellfound": ("throttle", "wellfound", 1.0, 0.25, 1000, None),
        "linkedin": ("linkedin", "linkedin", 45.0, 0.3, 50, 15),
        "ziprecruiter": ("ziprecruiter", "ziprecruiter", 3.0, 0.25, 100, None),
        "indeed": ("indeed", "indeed", 2.0, 0.25, 250, None),
        "ats": ("ats", "ats", 2.0, 0.25, 250, None),
        "dice": ("dice", "dice", 2.0, 0.25, 200, None),
        "builtin": ("builtin", "builtin", 2.0, 0.25, 200, None),
        "mygreenhouse": ("mygreenhouse", "mygreenhouse", 1.5, 0.25, 300, None),
    }
    throttles: dict[str, Throttle] = {}
    for key, (cfg_key, plat, def_delay, def_jitter, def_day, def_hour) in throttle_specs.items():
        sec_cfg = config.get(cfg_key) or {}
        delay_key = "min_delay_between_applies_sec" if key == "linkedin" else "min_delay_sec"
        max_hr = int(sec_cfg.get("max_per_hour", def_hour)) if def_hour is not None else None
        throttles[key] = Throttle(
            min_delay_sec=float(sec_cfg.get(delay_key, def_delay)),
            jitter_pct=float(sec_cfg.get("jitter_pct", def_jitter)),
            max_per_day=int(sec_cfg.get("max_per_day", def_day)),
            max_per_hour=max_hr,
            csv_path=str(ctx.csv_path),
            platform=plat,
        )
    wf_throttle = throttles["wellfound"]
    li_throttle = throttles["linkedin"]
    zr_throttle = throttles["ziprecruiter"]
    in_throttle = throttles["indeed"]
    ats_throttle = throttles["ats"]
    dice_throttle = throttles["dice"]
    bi_throttle = throttles["builtin"]
    mg_throttle = throttles["mygreenhouse"]

    if getattr(args, "assisted", False):
        mode_label = "ASSISTED (fills forms, stops at Submit for your click)"
    else:
        mode_label = "LIVE (--send)" if args.send else "DRY-RUN (pass --send to submit)"
    logger.info(
        "Starting MK AutoApply v%s | candidate=%s | platform=%s | mode=%s",
        MK_VERSION,
        ctx.candidate_id,
        args.platform,
        mode_label,
    )
    print(f"MK AutoApply v{MK_VERSION} | candidate={ctx.candidate_id} | platform={args.platform} | mode={mode_label}")

    totals = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "blocked": 0}
    totals_lock = threading.Lock()

    def _merge(counts: dict[str, int]) -> None:
        with totals_lock:
            for k, v in counts.items():
                totals[k] = totals.get(k, 0) + v

    _csv = str(ctx.csv_path)
    _unk = str(ctx.unknown_questions_path)
    _bdir = str(ctx.browser_data_dir)
    _qstate = str(ctx.queue_state_path)
    _wf_q = str(ctx.queues_dir / "wellfound.jsonl")
    _ats_q = str(ctx.queues_dir / "ats_overflow.jsonl")
    _port = ctx.cdp_port
    _stop_file = ctx.stop_file

    def _run_wf() -> None:
        _merge(
            run_wellfound(
                config=config,
                answers=answers,
                throttle=wf_throttle,
                send=args.send,
                limit=args.limit,
                queue_path=_wf_q,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                profile=profile,
                cdp_port=_port,
                stop_file=_stop_file,
            )
        )

    def _run_li() -> None:
        _merge(
            run_linkedin(
                config=config,
                profile=profile,
                answers=answers,
                throttle=li_throttle,
                send=args.send,
                limit=args.limit,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                cdp_port=_port,
                driver=args.linkedin_driver,
            )
        )

    def _run_zr() -> None:
        _merge(
            run_ziprecruiter(
                config=config,
                profile=profile,
                answers=answers,
                throttle=zr_throttle,
                send=args.send,
                limit=args.limit,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                cdp_port=_port,
                overflow_queue_path=_ats_q,
            )
        )

    def _run_in() -> None:
        _merge(
            run_indeed(
                config=config,
                profile=profile,
                answers=answers,
                throttle=in_throttle,
                send=args.send,
                limit=args.limit,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                assisted=getattr(args, "assisted", False),
                cdp_port=_port,
                overflow_queue_path=_ats_q,
            )
        )

    def _run_ats() -> None:
        _merge(
            run_ats(
                config=config,
                profile=profile,
                answers=answers,
                throttle=ats_throttle,
                send=args.send,
                limit=args.limit,
                queue_path=_ats_q,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                cdp_port=_port,
            )
        )

    def _run_dice() -> None:
        _merge(
            run_dice(
                config=config,
                profile=profile,
                answers=answers,
                throttle=dice_throttle,
                send=args.send,
                limit=args.limit,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                cdp_port=_port,
            )
        )

    def _run_builtin() -> None:
        _merge(
            run_builtin(
                config=config,
                profile=profile,
                answers=answers,
                throttle=bi_throttle,
                send=args.send,
                limit=args.limit,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                cdp_port=_port,
            )
        )

    def _run_mg() -> None:
        _merge(
            run_mygreenhouse(
                config=config,
                profile=profile,
                answers=answers,
                throttle=mg_throttle,
                send=args.send,
                limit=args.limit,
                csv_path=_csv,
                answers_path=_unk,
                profile_dir=_bdir,
                queue_state_path=_qstate,
                target_sent=args.target_sent,
                cdp_port=_port,
            )
        )

    def _run_hiringcafe() -> None:
        """Discovery only: HiringCafe exposes a read-only MCP endpoint and no apply API."""
        import subprocess as _sp
        script = Path(__file__).resolve().parent / "tools" / "discover_hiringcafe.py"
        _sp.run([sys.executable, "-u", str(script)], cwd=str(Path(__file__).resolve().parent.parent),
                check=False)

    dispatch = {
        "wellfound": _run_wf,
        "ziprecruiter": _run_zr,
        "mygreenhouse": _run_mg,
        "indeed": _run_in,
        "glassdoor": lambda: run_aggregator(config, "glassdoor", profile_dir=_bdir, queue_dir=str(ctx.queues_dir), cdp_port=_port),
        "simplyhired": lambda: run_aggregator(config, "simplyhired", profile_dir=_bdir, queue_dir=str(ctx.queues_dir), cdp_port=_port),
        "hiringcafe": _run_hiringcafe,
        "dice": _run_dice,
        "builtin": _run_builtin,
        "linkedin": _run_li,
        "ats": _run_ats,
    }
    if len(selected) == 1:
        dispatch[selected[0]]()
    else:
        # Ensure persistent Chrome CDP is awake once before launching isolated per-platform subprocesses.
        # Separate OS processes eliminate Playwright sync_api cross-thread greenlet TargetClosedError races.
        ensure_chrome_open(profile_dir=_bdir, port=_port)
        procs: list[tuple[str, subprocess.Popen[str]]] = []
        for idx, name in enumerate(selected):
            if name not in dispatch:
                continue
            if idx > 0:
                time.sleep(2.0)
            cmd = [
                sys.executable,
                "-u",
                str(Path(__file__).resolve()),
                "--platform",
                name,
                "--candidate",
                ctx.candidate_id,
                "--config",
                args.config,
            ]
            if getattr(args, "data_dir", None):
                cmd.extend(["--data-dir", str(args.data_dir)])
            if args.send:
                cmd.append("--send")
            if args.limit is not None:
                cmd.extend(["--limit", str(args.limit)])
            if args.target_sent is not None:
                cmd.extend(["--target-sent", str(args.target_sent)])
            if args.linkedin_driver != "extension":
                cmd.extend(["--linkedin-driver", args.linkedin_driver])
            if getattr(args, "skip_profile_check", False):
                cmd.append("--skip-profile-check")
            proc = subprocess.Popen(cmd, stdout=None, stderr=None, text=True)
            procs.append((name, proc))
        for _name, proc in procs:
            proc.wait()
        return 0

    print(
        f"\nSummary: submitted={totals['submitted']} "
        f"skipped={totals['skipped']} "
        f"failed={totals['failed']} "
        f"blocked={totals['blocked']} "
        f"dry_run={totals['dry_run']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
