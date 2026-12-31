#!/usr/bin/env python3
"""Direct company apply pass over a discovery queue (HiringCafe by default).

HiringCafe's MCP endpoint only discovers; its job pages expose the employer's real
application destination behind a "Apply directly on employer's site" button.  This pass
walks unprocessed queue items one by one and:

  1. opens the HiringCafe job page in the shared automation Chrome;
  2. clicks the apply button and captures the employer tab that opens;
  3. hands the employer URL to ``core.direct.engine.apply_direct_job`` (ATS driver when the
     vendor is supported by a wired driver, generic form handler for custom career pages);
  4. records the outcome in ``applications.csv`` under ``platform=hiringcafe``.

Respects the company guard, eligibility/target-role pre-filters, STOP file and tab
admission limits.  Dry-run unless ``--send``.

    .venv/bin/python scripts/ops/direct_apply_pass.py --limit 10
    .venv/bin/python scripts/ops/direct_apply_pass.py --limit 25 --send
"""

from __future__ import annotations

import argparse
import os
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.candidates import resolve_candidate_context  # noqa: E402
from core.candidates.live_gate import pre_dispatch_gate  # noqa: E402
from core.common import company_guard  # noqa: E402
from core.common.answers import load_answers  # noqa: E402
from core.common.browser import get_context  # noqa: E402
from core.common.eligibility import evaluate_posting_eligibility  # noqa: E402
from core.common.logger import log_application  # noqa: E402
from core.common.pause import is_paused  # noqa: E402
from core.common.target_roles import load_target_roles, title_matches  # noqa: E402
from core.direct.engine import apply_direct_job, load_direct_config  # noqa: E402

APPLY_BTN = '[data-testid="job-page-apply"]'
_REMOTE_BOARD_DOMAINS = (
    "remoteok.com",
    "remotive.com",
    "himalayas.app",
    "jobicy.com",
    "workingnomads.com",
    "workingnomads.co",
    "arbeitnow.",
    "nodesk.co",
    "justremote.co",
    "weworkremotely.com",
    "dailyremote.com",
    "remoterocketship.com",
    "jobspresso.co",
)
_BOARD_APPLY_SELECTOR = (
    'a[href$="/apply"], a[href*="/apply?"], a[href*="/l/"], a.action-apply, '
    'a:has-text("Apply for this position"), a:has-text("Apply for this job"), '
    'a:has-text("Apply on company"), a:has-text("Apply directly"), '
    'a:has-text("Apply Now"), a:has-text("Apply now"), '
    'button:has-text("Apply for this position"), button:has-text("Apply for this job"), '
    'button:has-text("Apply Now"), button:has-text("Apply"), a:has-text("Apply")'
)


def _load_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _ledger_seen(csv_path: Path, *, retry_reasons: set[str] | None = None) -> set[str]:
    """Job ids/urls already decided in the ledger.

    Dry-run rows do not consume a job.  With ``retry_reasons`` the latest decision for a
    job is allowed to be retried when it was ``skipped`` with one of those reasons (used
    after fixing a handler that previously could not reach the employer page).
    """
    retry = {str(r) for r in (retry_reasons or set())}
    last: dict[str, tuple[str, str]] = {}
    urls: dict[str, str] = {}
    counts: dict[str, int] = {}
    try:
        with csv_path.open(newline="", encoding="utf-8", errors="replace") as fh:
            reader = csv.reader(fh)
            next(reader, None)
            for row in reader:
                if len(row) < 7:
                    continue
                jid = str(row[2]).strip()
                status = str(row[6]).strip()
                reason = str(row[7]).strip() if len(row) > 7 else ""
                last[jid] = (status, reason)
                urls[jid] = str(row[5]).strip()
                counts[jid] = counts.get(jid, 0) + 1
    except FileNotFoundError:
        return set()
    seen: set[str] = set()
    for jid, (status, reason) in last.items():
        if status == "dry_run":
            continue
        # Retry once: only when the job has exactly one earlier row (the initial skip/transient crash).
        if retry and counts.get(jid, 0) <= 2 and (
            (status == "skipped" and reason in retry)
            or (status == "failed" and any(t in reason.lower() for t in ("connection closed", "has been closed", "targetclosederror", "navigation_error")))
        ):
            continue
        seen.add(jid)
        seen.add(urls.get(jid, ""))
    return seen


def _load_queue(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queue", nargs="+", default=["queue/portal_hiringcafe.jsonl"])
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--limit", type=int, default=15)
    ap.add_argument("--send", action="store_true", help="Submit applications (default: dry-run).")
    ap.add_argument("--sleep", type=float, default=2.5, help="Seconds between jobs.")
    ap.add_argument("--csv", default="applications.csv")
    ap.add_argument("--profile", default="profile.json")
    ap.add_argument("--answers", default="answers.json")
    ap.add_argument("--unknown", default="logs/unknown_questions.json")
    ap.add_argument("--candidate", default=None,
                    help="Candidate ID (e.g. MK-0001). Falls back to MK_CANDIDATE_ID when set.")
    ap.add_argument("--data-dir", default=None,
                    help="Candidate registry data directory override.")
    ap.add_argument("--retry-skipped", action="store_true",
                    help="Retry jobs previously skipped for a fixable handler reason "
                         "(no_submit_button / hiringcafe_no_apply_button / hiringcafe_no_external_target).")
    args = ap.parse_args()

    cfg_path = Path(args.config)
    config = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    config = config or {}
    candidate_id = (args.candidate or os.environ.get("MK_CANDIDATE_ID") or "").strip() or None
    data_dir = Path(args.data_dir) if args.data_dir else None
    stop_file = ROOT / "STOP"
    ctx = None

    if candidate_id:
        ctx = resolve_candidate_context(candidate_id, repo_root=ROOT, data_dir=data_dir)
        stop_file = ctx.stop_file
        os.environ["MK_CANDIDATE_STOP_FILE"] = str(stop_file)
        os.environ["MK_EVIDENCE_DIR"] = str(ctx.evidence_dir)
        gate_rc = pre_dispatch_gate(args, ROOT, ctx)
        if gate_rc is not None:
            return gate_rc
    else:
        os.environ["MK_CANDIDATE_STOP_FILE"] = str(stop_file)  # pre-submit hold check
        if is_paused(stop_file, ROOT):
            print("[direct-pass] STOP/PAUSE present — exiting before opening any browser", flush=True)
            return 0
        if args.send:
            ctx = resolve_candidate_context("MK-0001", repo_root=ROOT, data_dir=data_dir)
            stop_file = ctx.stop_file
            os.environ["MK_CANDIDATE_STOP_FILE"] = str(stop_file)
            os.environ["MK_EVIDENCE_DIR"] = str(ctx.evidence_dir)
            gate_rc = pre_dispatch_gate(args, ROOT, ctx)
            if gate_rc is not None:
                return gate_rc

    profile = ctx.load_profile() if (ctx is not None and args.profile == "profile.json") else _load_json(Path(args.profile))
    answers = ctx.load_answers() if (ctx is not None and args.answers == "answers.json") else load_answers(args.answers)
    target_roles = load_target_roles(config)
    csv_path = str(ctx.csv_path) if (ctx is not None and args.csv == "applications.csv") else args.csv
    unknown_path = str(ctx.unknown_questions_path) if (ctx is not None and args.unknown == "logs/unknown_questions.json") else args.unknown
    raw_queues = args.queue if isinstance(args.queue, list) else [args.queue]
    queue_paths: list[Path] = []
    for rq in raw_queues:
        if ctx is not None and rq == "queue/portal_hiringcafe.jsonl":
            queue_paths.append(ctx.queues_dir / "portal_hiringcafe.jsonl")
        else:
            queue_paths.append(Path(rq))
    browser_dir = str(ctx.browser_data_dir) if ctx is not None else "./user_data"
    cdp_port = int(ctx.cdp_port) if ctx is not None else 9222
    retry_reasons = {"no_submit_button", "hiringcafe_no_apply_button", "hiringcafe_no_external_target",
                     "company_already_applied", "board_apply_stayed_on_portal", "board_no_apply_button"} if args.retry_skipped else set()
    seen = _ledger_seen(Path(csv_path), retry_reasons=retry_reasons)
    queue: list[dict[str, Any]] = []
    for qp in queue_paths:
        if qp.exists():
            queue.extend(_load_queue(qp))
    dcfg = load_direct_config(config, config_path=args.config)

    # Newest first: posted_at is ISO date on hiringcafe records.
    candidates = sorted(
        [r for r in queue if str(r.get("job_id") or r.get("id") or r.get("url") or "") and str(r.get("url") or "")],
        key=lambda r: str(r.get("posted_at") or r.get("discovered_at") or ""),
        reverse=True,
    )
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0, "needs_review": 0, "submission_unknown": 0}
    handled = 0

    def _count(status: str) -> None:
        key = status if status in counts else "failed"
        counts[key] = counts.get(key, 0) + 1

    with get_context(profile_dir=browser_dir, headless=False, port=cdp_port, keep_open=True) as (ctx_browser, page):
        for rec in candidates:
            if handled >= args.limit:
                break
            if is_paused(stop_file, ROOT):
                print("[direct-pass] STOP/PAUSE present — exiting", flush=True)
                break
            if ctx is not None and args.send:
                allowed, gate_reason = ctx.can_submit(send=True, global_root=ROOT)
                if not allowed:
                    print(f"[direct-pass] Candidate no longer authorized ({gate_reason}) — exiting", flush=True)
                    return 2
            job_id = str(rec.get("job_id") or rec.get("id") or "")
            url = str(rec.get("url") or "")
            if not job_id and url:
                import hashlib as _hl
                job_id = _hl.sha1(url.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
            title = str(rec.get("title") or "")
            company = str(rec.get("company") or "")
            src_platform = str(rec.get("source") or "hiringcafe").split(":")[0]
            if src_platform not in ("hiringcafe", "remote_feed", "direct"):
                src_platform = "direct"
            if job_id in seen or url in seen:
                continue

            if not title_matches(title, target_roles):
                log_application(platform=src_platform, job_id=job_id, title=title, company=company,
                                url=url, status="skipped", reason="outside_target_roles", csv_path=csv_path)
                seen.add(job_id)
                seen.add(url)
                _count("skipped")
                handled += 1
                continue
            elig = evaluate_posting_eligibility(title, "", profile=profile, min_description_chars=0)
            if elig.get("decision") == "ineligible":
                log_application(platform=src_platform, job_id=job_id, title=title, company=company,
                                url=url, status="skipped", reason=f"ineligible_eligibility: {elig.get('reason','')}",
                                csv_path=csv_path)
                seen.add(job_id)
                seen.add(url)
                _count("skipped")
                handled += 1
                continue
            gate = company_guard.claim_for_application(
                company, csv_path=csv_path, owner=f"{src_platform}-direct", title=title, url=url,
                job_id=job_id, platform=src_platform,
            )
            if gate:
                log_application(platform=src_platform, job_id=job_id, title=title, company=company,
                                url=url, status="skipped", reason=gate, csv_path=csv_path)
                seen.add(job_id)
                seen.add(url)
                _count("skipped")
                handled += 1
                continue

            popup = None
            employer_url = ""
            status = "failed"
            reason = ""
            try:
                low_url = url.lower()
                is_hc = "hiringcafe.com" in low_url
                is_board = any(dom in low_url for dom in _REMOTE_BOARD_DOMAINS)
                if not is_hc and not is_board:
                    # Direct career URL: pass directly to direct-career engine.
                    employer_url = url
                    res = apply_direct_job(
                        page=page,
                        job={"title": title, "company": company, "external_url": employer_url,
                             "listing_url": url, "source": src_platform, "job_id": job_id},
                        answer_bank=answers, profile=profile, send=args.send,
                        answers_path=unknown_path, config=dcfg,
                    )
                    status = str(res.get("status") or "failed")
                    reason = str(res.get("reason") or "")
                    if "has been closed" in reason.lower() or "connection closed" in reason.lower() or page.is_closed():
                        company_guard.release_company(company, csv_path=csv_path, title=title, url=url, job_id=job_id)
                        print(f"[direct-pass] browser closed during {title[:40]} @ {company[:25]}; halting pass cleanly", flush=True)
                        break
                elif is_board:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1500)
                    board_host = next((dom for dom in _REMOTE_BOARD_DOMAINS if dom in low_url), "")
                    btn = page.locator(_BOARD_APPLY_SELECTOR).first
                    if btn.count() == 0:
                        status, reason = "skipped", "board_no_apply_button"
                    else:
                        from urllib.parse import urljoin
                        href = (btn.get_attribute("href") or "").strip()
                        abs_href = urljoin(url, href) if href and not href.startswith("#") and not href.lower().startswith("javascript:") else ""
                        if abs_href.startswith("http") and board_host and board_host not in abs_href.lower():
                            employer_url = abs_href
                        elif abs_href.startswith("http"):
                            try:
                                page.goto(abs_href, wait_until="domcontentloaded", timeout=25000)
                                page.wait_for_timeout(1800)
                                cur_u = str(page.url or "")
                                if cur_u.startswith("http") and board_host and board_host not in cur_u.lower():
                                    employer_url = cur_u
                            except Exception:
                                pass
                        if not employer_url:
                            try:
                                with ctx_browser.expect_page(timeout=8000) as np_info:
                                    btn.click(timeout=5000)
                                popup = np_info.value
                                try:
                                    popup.wait_for_load_state("domcontentloaded", timeout=15000)
                                except Exception:
                                    pass
                                popup.wait_for_timeout(1200)
                                cur_u = str(popup.url or "")
                                if cur_u.startswith("http") and (not board_host or board_host not in cur_u.lower()):
                                    employer_url = cur_u
                            except Exception:
                                cur_u = str(page.url or "")
                                if cur_u.startswith("http") and (not board_host or board_host not in cur_u.lower()):
                                    employer_url = cur_u
                        if not employer_url:
                            status, reason = "skipped", "board_apply_stayed_on_portal"
                        else:
                            try:
                                from core.platforms.ats.overflow import record_overflow_url
                                ov_q = str(ctx.queues_dir / "ats_overflow.jsonl") if ctx is not None else "queue/ats_overflow.jsonl"
                                record_overflow_url(src_platform, title, company, employer_url, queue_path=ov_q)
                            except Exception:
                                pass
                            res = apply_direct_job(
                                page=popup if popup is not None else page,
                                job={"title": title, "company": company, "external_url": employer_url,
                                     "listing_url": url, "source": src_platform, "job_id": job_id},
                                answer_bank=answers, profile=profile, send=args.send,
                                answers_path=unknown_path, config=dcfg,
                            )
                            status = str(res.get("status") or "failed")
                            reason = str(res.get("reason") or "")
                            if "has been closed" in reason.lower() or "connection closed" in reason.lower() or page.is_closed():
                                company_guard.release_company(company, csv_path=csv_path, title=title, url=url, job_id=job_id)
                                print(f"[direct-pass] browser closed during {title[:40]} @ {company[:25]}; halting pass cleanly", flush=True)
                                break
                else:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1800)
                    btn = page.locator(APPLY_BTN).first
                    if btn.count() == 0:
                        status, reason = "skipped", "hiringcafe_no_apply_button"
                    else:
                        try:
                            with ctx_browser.expect_page(timeout=12000) as np_info:
                                btn.click(timeout=5000)
                            popup = np_info.value
                            try:
                                popup.wait_for_load_state("domcontentloaded", timeout=20000)
                            except Exception:
                                pass
                            deadline = time.time() + 10.0
                            while time.time() < deadline:
                                cur_url = str(popup.url or "")
                                if cur_url.startswith("http") and "hiringcafe.com" not in cur_url.lower():
                                    break
                                if popup.is_closed():
                                    break
                                try:
                                    popup.wait_for_timeout(400)
                                except Exception:
                                    break
                            employer_url = str(popup.url or "")
                            if not employer_url.startswith("http") or "hiringcafe.com" in employer_url.lower():
                                page_url = str(page.url or "")
                                if page_url.startswith("http") and "hiringcafe.com" not in page_url.lower():
                                    employer_url = page_url
                        except Exception as exc:  # noqa: BLE001
                            cur = str(page.url or "")
                            if "hiringcafe.com" not in cur.lower() and cur.startswith("http"):
                                employer_url = cur
                            else:
                                status, reason = "skipped", f"hiringcafe_no_external_target: {type(exc).__name__}"
                        if employer_url and "hiringcafe.com" in employer_url.lower():
                            status, reason = "skipped", "hiringcafe_apply_stayed_on_portal"

                        if not status.startswith("skipped"):
                            res = apply_direct_job(
                                page=popup if popup is not None else page,
                                job={"title": title, "company": company, "external_url": employer_url,
                                     "listing_url": url, "source": "hiringcafe", "job_id": job_id},
                                answer_bank=answers, profile=profile, send=args.send,
                                answers_path=unknown_path, config=dcfg,
                            )
                            status = str(res.get("status") or "failed")
                            reason = str(res.get("reason") or "")
            except Exception as exc:  # noqa: BLE001
                _emsg = f"{type(exc).__name__}: {str(exc).splitlines()[0][:120]}"
                if any(m in _emsg.lower() for m in ("connection closed", "has been closed", "targetclosederror")):
                    company_guard.release_company(company, csv_path=csv_path, title=title, url=url, job_id=job_id)
                    print(f"[direct-pass] browser connection closed at {title[:40]} @ {company[:25]}; halting pass cleanly", flush=True)
                    break
                status, reason = "failed", f"direct_pass_error: {_emsg}"
            finally:
                if popup is not None:
                    _keep_pop = False
                    try:
                        from core.common import human_intervention as _hi
                        from core.common.tab_registration import tab_is_protected

                        _keep_pop = bool(_hi.page_is_protected(popup) or tab_is_protected(popup))
                    except Exception:
                        _keep_pop = False
                    if not _keep_pop:
                        try:
                            popup.close()
                        except Exception:
                            pass

            csv_status = "skipped" if status == "blocked" else status
            log_application(platform=src_platform, job_id=job_id, title=title, company=company,
                            url=url, status=csv_status, reason=reason[:200], csv_path=csv_path)
            ambiguous = status in ("submission_unknown", "needs_review", "captcha_after_submit")
            if status != "submitted" and not ambiguous:
                company_guard.release_company(company, csv_path=csv_path, title=title, url=url, job_id=job_id)
            seen.add(job_id)
            seen.add(url)
            _count(status)
            handled += 1
            print(f"[direct-pass {handled}/{args.limit}] {status}: {title[:50]} @ {company[:30]} "
                  f"{(reason[:60] + ' ') if reason else ''}-> {employer_url[:70]}", flush=True)
            time.sleep(max(0.0, args.sleep))

    print(json.dumps({"handled": handled, "counts": counts, "mode": "send" if args.send else "dry_run"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
