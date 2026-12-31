"""Platform worker loops extracted from scripts/run.py for modularity and testability."""

from __future__ import annotations

import csv as _csv
import json
import re
from pathlib import Path
from typing import Any, Callable

import yaml

from core.common import company_guard, page_recovery
from core.common.browser import get_context
from core.common.lifecycle import is_ambiguous_outcome
from core.common.logger import get_logger, get_submitted_job_ids, log_application, log_health
from core.common.queue_state import QueueState
from core.common.throttle import Throttle
from core.platforms import builtin, dice, mygreenhouse
from core.platforms.ats import linkedin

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


def _matches_title_keywords(title: str, keywords: list[str]) -> bool:
    """True if title matches at least one configured role/keyword filter."""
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
    get_context_fn: Callable[..., Any] = get_context,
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

    with get_context_fn(profile_dir=profile_dir, headless=False, port=cdp_port) as (_ctx, page):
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


def _recover_tab(ctx: Any, page: Any) -> Any | None:
    """Open a replacement tab on the same browser context after mid-run tab closure."""
    try:
        if page is not None and hasattr(page, "is_closed") and not page.is_closed():
            return page
    except Exception:
        pass
    try:
        if ctx is not None and hasattr(ctx, "new_page"):
            return ctx.new_page()
    except Exception:
        return None
    return None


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
    get_context_fn: Callable[..., Any] = get_context,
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

    with get_context_fn(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, tab_domain=f"{platform_name}.com") as (_ctx, page):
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
                try:
                    page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1500)
                    blocked_now = driver_mod.is_blocked(page)
                    cards = [] if blocked_now else driver_mod.extract_job_cards(page)
                except Exception as exc:
                    if page_recovery.is_closed_error(exc) or (hasattr(page, "is_closed") and page.is_closed()):
                        new_page = _recover_tab(_ctx, page)
                        if new_page is None:
                            halted = True
                            break
                        page = new_page
                        continue
                    raise

                if blocked_now:
                    log_health(platform_name, "blocked_captcha", f"Captcha challenge on {search_url}")
                    print(f"HALTED: {platform_name} challenge detected — resolve manually.", flush=True)
                    halted = True
                    break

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
                    try:
                        res = driver_mod.apply_to_job(
                            page=page,
                            job=card,
                            answer_bank=answers,
                            profile=profile,
                            send=send,
                            answers_path=answers_path,
                        )
                    except Exception as exc:
                        if page_recovery.is_closed_error(exc) or (hasattr(page, "is_closed") and page.is_closed()):
                            company_guard.release_company(company, csv_path=csv_path, title=title, url=job_url, job_id=job_id)
                            new_page = _recover_tab(_ctx, page)
                            if new_page is None:
                                halted = True
                                break
                            page = new_page
                            continue
                        res = {"status": "failed", "reason": f"apply_error: {str(exc).splitlines()[0][:120]}"}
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
    get_context_fn: Callable[..., Any] = get_context,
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

    with get_context_fn(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True, tab_domain="greenhouse.io") as (_ctx, work_page):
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
                            work_page.wait_for_timeout(850)
                            nav_ok = True
                            break
                        except Exception as exc:
                            logger.warning("MyGreenhouse search nav error (%s): %s", search_url, str(exc).splitlines()[0])
                            if page_recovery.is_closed_error(exc) or work_page.is_closed():
                                recovered = _recover_tab(_ctx, work_page)
                                if recovered is None:
                                    halted = True
                                    break
                                work_page = recovered
                                continue
                            work_page.wait_for_timeout(1200)
                    if halted:
                        break
                    if not nav_ok:
                        continue

                    try:
                        mg_blocked = mygreenhouse.is_blocked(work_page)
                        mg_logged_in = False if mg_blocked else mygreenhouse.is_logged_in(work_page)
                        cards = [] if (mg_blocked or not mg_logged_in) else mygreenhouse.extract_job_cards(work_page, scroll_batches=0)
                    except Exception as exc:
                        if page_recovery.is_closed_error(exc) or work_page.is_closed():
                            recovered = _recover_tab(_ctx, work_page)
                            if recovered is None:
                                halted = True
                                break
                            work_page = recovered
                            continue
                        raise

                    if mg_blocked:
                        log_health("mygreenhouse", "blocked_captcha", f"Captcha challenge on {search_url}")
                        print("HALTED: MyGreenhouse challenge detected — resolve manually.", flush=True)
                        halted = True
                        break
                    if not mg_logged_in:
                        log_health("mygreenhouse", "needs_login", "Session signed out on my.greenhouse.io")
                        print("HALTED: MyGreenhouse sign-in required — run setup_mygreenhouse_profile.py.", flush=True)
                        halted = True
                        break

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
                        try:
                            res = mygreenhouse.apply_to_job(
                                page=work_page,
                                job=card,
                                answer_bank=answers,
                                profile=profile,
                                send=send,
                                answers_path=answers_path,
                                csv_path=csv_path,
                            )
                        except Exception as exc:
                            if page_recovery.is_closed_error(exc) or work_page.is_closed():
                                company_guard.release_company(company, csv_path=csv_path, title=title, url=job_url, job_id=job_id)
                                recovered = _recover_tab(_ctx, work_page)
                                if recovered is None:
                                    halted = True
                                    break
                                work_page = recovered
                                continue
                            res = {"status": "failed", "reason": f"apply_error: {str(exc).splitlines()[0][:120]}"}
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
    get_context_fn: Callable[..., Any] = get_context,
) -> dict[str, int]:
    """Discovery-only run for Glassdoor / SimplyHired across their country entries."""
    from core.platforms.aggregator import driver as agg

    cfg = (config.get("portals") or {}).get(portal) or {}
    keywords = str(cfg.get("keywords") or "AI Engineer")
    max_pages = int(cfg.get("max_pages", 1) or 1)
    entries = cfg.get("entries") or []
    counts = {"discovered": 0, "queued": 0}
    if not entries:
        print(f"[{portal}] no country entries configured under portals.{portal}.entries", flush=True)
        return counts

    with get_context_fn(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True) as (_ctx, page):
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


def run_naukrigulf(
    config: dict[str, Any],
    profile_dir: str = "./user_data",
    queue_dir: str = "queue",
    target_sent: int | None = None,
    send: bool = False,
    cdp_port: int | None = None,
    get_context_fn: Callable[..., Any] = get_context,
    csv_path: str = "applications.csv",
    answers_path: str = "logs/unknown_questions.json",
    profile: dict[str, Any] | None = None,
    answers: dict[str, str] | None = None,
    stop_file: Path | str | None = None,
) -> dict[str, int]:
    """Run the NaukriGulf (Dubai/Gulf) Easy-Apply queue in the persistent Chrome session."""
    from core.platforms.naukrigulf import driver as ng

    _stop = Path(stop_file) if stop_file else None
    target = int(target_sent or 100)
    # Refresh the queue only when fresh (unblocked) queued jobs run low — discovery is slow
    # and heavy, so it must not run before every apply pass.
    try:
        import json as _json
        import subprocess as _sp
        import sys as _sys

        qpath = Path(queue_dir) / "portal_naukrigulf.jsonl"
        free = 0
        if qpath.exists():
            idx = company_guard._applied_index(csv_path)
            blocked = set(idx["by_company_id"])
            for line in qpath.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        rec = _json.loads(line)
                    except Exception:
                        continue
                    ids = company_guard.company_identifiers(rec.get("company", ""), rec.get("url", ""))
                    if not any(i in blocked for i in ids):
                        free += 1
        if free < 5:
            disc = Path(__file__).resolve().parent.parent.parent / "scripts" / "tools" / "discover_naukrigulf.py"
            if disc.exists():
                print(f"[naukrigulf] fresh queue low ({free}) — refreshing discovery", flush=True)
                disc_cmd = [
                    _sys.executable, "-u", str(disc),
                    "--limit", "100", "--max-pages", "2",
                    "--queue", str(qpath),
                    "--csv", str(csv_path),
                    "--profile-dir", str(profile_dir),
                ]
                if cdp_port:
                    disc_cmd.extend(["--cdp-port", str(cdp_port)])
                _sp.run(disc_cmd, timeout=480, check=False)
        else:
            print(f"[naukrigulf] {free} fresh queued jobs — skipping discovery", flush=True)
    except Exception as _exc:  # noqa: BLE001 - discovery must never break applying
        print(f"[naukrigulf] discovery skipped: {str(_exc)[:100]}", flush=True)
    counts = {"submission_unknown": 0, "submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    with get_context_fn(profile_dir=profile_dir, headless=False, port=cdp_port, keep_open=True) as (ctx, _page):
        # Up to 6 passes with a FRESH tab each time: another runner occasionally closes tabs
        # in the shared Chrome; aborting the pass and reopening makes the queue resilient.
        for _pass in range(6):
            if counts["submitted"] >= target:
                break
            if Path("STOP").exists() or Path("PAUSE").exists() or (_stop and _stop.exists()):
                break
            try:
                from core.common.tab_registration import new_driver_tab, release_driver_page

                tab = new_driver_tab(ctx, kind="application", platform="naukrigulf", origin="naukrigulf_pass")
                if tab is None:
                    print("[naukrigulf] tab admission refused — stopping pass.", flush=True)
                    break
            except Exception as exc:
                print(f"[naukrigulf] could not open a tab: {str(exc)[:80]}", flush=True)
                break
            try:
                pass_counts = ng.apply_from_queue(
                    tab,
                    Path(queue_dir) / "portal_naukrigulf.jsonl",
                    answer_bank=answers,
                    profile=profile,
                    send=send,
                    target=target - counts["submitted"],
                    csv_path=csv_path,
                    answers_path=answers_path,
                    stop_file=stop_file,
                )
            finally:
                try:
                    from core.common.tab_registration import release_driver_page, tab_is_protected

                    if not tab_is_protected(tab):
                        release_driver_page(tab, reason="naukrigulf_pass_done")
                        if not tab.is_closed():
                            tab.close()
                except Exception:
                    pass
            for k in counts:
                counts[k] += pass_counts.get(k, 0)
            # nothing happened in this pass → stop retrying
            if pass_counts.get("submission_unknown") or not any(pass_counts.values()):
                break
    print(
        f"\nSummary: submitted={counts['submitted']} skipped={counts['skipped']} "
        f"failed={counts['failed']} dry_run={counts['dry_run']}",
        flush=True,
    )
    return counts


def run_simplyhired_batch(
    config: dict[str, Any],
    *,
    ctx: Any,
    target_sent: int | None = None,
    send: bool = False,
    data_dir: str | None = None,
    config_path: str = "config.yaml",
) -> None:
    """Run SimplyHired discovery into candidate queues and candidate-scoped portal_batch."""
    from core.runner.simplyhired import run_country_batches

    run_aggregator(
        config,
        "simplyhired",
        profile_dir=str(ctx.browser_data_dir),
        queue_dir=str(ctx.queues_dir),
        cdp_port=ctx.cdp_port,
    )
    entries = ((config.get("portals") or {}).get("simplyhired") or {}).get("entries") or []
    countries = [str(e.get("country") or "").upper() for e in entries if e.get("country")]
    if not countries:
        return
    run_country_batches(
        ctx,
        countries,
        target=int(target_sent or 100),
        send=send,
        data_dir=data_dir,
        config=config_path,
        root=Path(__file__).resolve().parent.parent.parent,
    )


def build_throttles(config: dict[str, Any], csv_path: str | Path) -> dict[str, Throttle]:
    """Build per-platform Throttle objects bound to one candidate's csv_path."""
    specs: dict[str, tuple[str, str, float, float, int, int | None]] = {
        "wellfound": ("throttle", "wellfound", 1.0, 0.25, 1000, None),
        "linkedin": ("linkedin", "linkedin", 45.0, 0.3, 50, 15),
        "ziprecruiter": ("ziprecruiter", "ziprecruiter", 3.0, 0.25, 100, None),
        "indeed": ("indeed", "indeed", 2.0, 0.25, 250, None),
        "ats": ("ats", "ats", 2.0, 0.25, 250, None),
        "dice": ("dice", "dice", 2.0, 0.25, 200, None),
        "builtin": ("builtin", "builtin", 2.0, 0.25, 200, None),
        "mygreenhouse": ("mygreenhouse", "mygreenhouse", 1.5, 0.25, 300, None),
    }
    global_cfg = config.get("throttle") or {}
    global_raw = global_cfg.get("max_per_day")
    global_cap: int | None = None
    global_explicit_unlimited = False
    if global_raw is not None:
        try:
            g = max(0, int(global_raw))
            if g > 0:
                global_cap = g
            else:
                global_explicit_unlimited = True
        except (TypeError, ValueError):
            pass

    out: dict[str, Throttle] = {}
    for key, (cfg_key, plat, def_delay, def_jitter, def_day, def_hour) in specs.items():
        sec_cfg = config.get(cfg_key) or {}
        plat_raw = sec_cfg.get("max_per_day")
        finite_caps: list[int] = []
        if global_cap is not None:
            finite_caps.append(global_cap)
        if plat_raw is not None:
            try:
                p = max(0, int(plat_raw))
                if p > 0:
                    finite_caps.append(p)
            except (TypeError, ValueError):
                pass
        if finite_caps:
            eff_day = min(finite_caps)
        elif global_explicit_unlimited and plat_raw is None:
            eff_day = 0
        else:
            # Missing config never silently becomes unlimited (0).
            eff_day = int(def_day)
        delay_key = "min_delay_between_applies_sec" if key == "linkedin" else "min_delay_sec"
        max_hr = int(sec_cfg.get("max_per_hour", def_hour)) if def_hour is not None else None
        out[key] = Throttle(
            min_delay_sec=float(sec_cfg.get(delay_key, def_delay)),
            jitter_pct=float(sec_cfg.get("jitter_pct", def_jitter)),
            max_per_day=eff_day,
            max_per_hour=max_hr,
            csv_path=str(csv_path),
            platform=plat,
        )
    return out
