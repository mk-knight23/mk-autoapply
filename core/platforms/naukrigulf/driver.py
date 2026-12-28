"""NaukriGulf (Dubai / Gulf) Easy-Apply driver.

Queue: ``queue/portal_naukrigulf.jsonl`` (records written by
``scripts/tools/discover_naukrigulf.py``).

Per job, in the logged-in persistent Chrome session:
  1. mandatory company guard + per-company claim (one company = one application/attempt);
  2. open the job page and click its ``Easy Apply`` / ``Apply`` button;
  3. classify the result page:
       - "You have successfully applied to '…'"  → submitted
       - NaukriGulf's profile-completion gate (``register/page1?applyNotReady=1``) →
         hold for manual profile completion;
       - anything else (e.g. the "Similar Jobs" redirect) → skipped with an honest reason;
  4. ledger row for every attempt; release the claim when not submitted.
"""

from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from typing import Any

from core.common import company_guard
from core.common.logger import get_submitted_job_ids, log_application

SUBMITTED_MARKER = "successfully applied"
COOLDOWN_PATH = Path("logs/naukrigulf_cooldown.txt")
COOLDOWN_SECONDS = 15 * 60

_EXP_RE = re.compile(r"experience\s*\n?\s*(\d+)\s*-\s*(\d+)\s*years", re.I)
_EXPIRED_MARKERS = (
    "this job is no longer available",
    "job has expired",
    "this job has expired",
    "no longer accepting applications",
    "position has been filled",
)


def parse_experience_range(body_text: str) -> tuple[int, int] | None:
    """Parse the 'Experience\\n8 - 13 Years' block from a NaukriGulf job page."""
    m = _EXP_RE.search(body_text or "")
    if not m:
        return None
    try:
        lo, hi = int(m.group(1)), int(m.group(2))
        return (lo, hi) if lo <= hi else (hi, lo)
    except Exception:
        return None


def is_expired_text(body_text: str) -> bool:
    low = (body_text or "").lower()
    return any(marker in low for marker in _EXPIRED_MARKERS)


def eligibility_skip_reason(body_text: str, years_of_experience: int = 3) -> str:
    """Pre-apply eligibility check: '' when eligible, else a no-attempt skip reason."""
    if is_expired_text(body_text):
        return "job_expired"
    rng = parse_experience_range(body_text)
    if rng and rng[0] > years_of_experience:
        return "naukrigulf_experience_mismatch"
    return ""


LOGIN_URL_MARKERS = ("/jobseeker/login", "/login")
LOGIN_TEXT_MARKERS = (
    "login to apply",
    "login to continue",
    "sign in to apply",
    "sign in to continue",
    "jobseeker login",
)
_TRANSIENT_NAV_TOKENS = (
    "net::err",
    "timeout",
    "timed out",
    "err_connection",
    "err_timed_out",
)


def is_login_page(url: str, body_text: str) -> bool:
    """True when NaukriGulf redirected to its login wall instead of the job page."""
    low_url = (url or "").strip().lower()
    if any(marker in low_url for marker in LOGIN_URL_MARKERS):
        return True
    low = (body_text or "").lower()
    return any(marker in low for marker in LOGIN_TEXT_MARKERS)


def _is_transient_nav_error(msg: str) -> bool:
    low = (msg or "").lower()
    return any(token in low for token in _TRANSIENT_NAV_TOKENS)


def navigate_job_page(page: Any, url: str, *, max_attempts: int = 2) -> tuple[bool, str, str, str]:
    """Open a job page, retrying once on transient navigation errors.

    Returns ``(ok, err_msg, page_url, body_text)``. A login redirect/URL is never retried —
    it is a deterministic wall, not a transient failure.
    """
    last_msg = ""
    for attempt in range(max_attempts):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2000)
            body = page.locator("body").first.inner_text(timeout=5000)
            return True, "", str(page.url or ""), str(body or "")
        except Exception as exc:
            last_msg = str(exc).splitlines()[0][:100]
            try:
                current_url = str(page.url or "")
            except Exception:
                current_url = ""
            if is_login_page(current_url, ""):
                return False, last_msg, current_url, ""
            if attempt + 1 >= max_attempts or not _is_transient_nav_error(last_msg):
                return False, last_msg, current_url, ""
            time.sleep(2.0)
    return False, last_msg, "", ""


def classify_apply_result(url: str, body_text: str) -> tuple[str, str]:
    """Map the post-click page to (status, reason)."""
    low_url = (url or "").lower()
    low = (body_text or "").lower()
    if SUBMITTED_MARKER in low:
        return "submitted", "naukrigulf_success"
    if is_login_page(url, body_text):
        return "skipped", "naukrigulf_login_required"
    if "applynotready" in low_url or "/register/page1" in low_url:
        return "gate", "profile_gate"
    if "already applied" in low or "you have applied" in low:
        return "skipped", "already_applied"
    if "simjobs" in low_url:
        return "skipped", "naukrigulf_not_eligible_or_unconfirmed"
    return "skipped", "naukrigulf_no_confirmation"


API_HEADERS = {
    "content-type": "application/json",
    "accept": "application/json",
    "appid": "205",
    "systemid": "2323",
    "locationid": "80",
    "device-type": "desktop",
    "client-type": "web",
}
API_URL = "/spapply/jobapplier/apply/v2?locationId=80&nationality="
_API_JS = """async ([url, jid, headers]) => {
    const r = await fetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify({xz: "", isFormBasedApply: "0", jobId: jid, jobType: "WEB", source: "self", QUPChecked: "0", applyReadyStatus: "Y"}),
      credentials: "include"
    });
    let j = null; try { j = await r.json(); } catch (e) {}
    return {status: r.status, json: j};
}"""


def classify_api_result(resp: dict[str, Any]) -> tuple[str, str]:
    """Classify the /spapply/jobapplier/apply/v2 response.

    Confirmed live contract (2026-12-21):
      {"status":200,"layerCode":200,"message":"You have Applied on the Job"}  -> submitted
      layerData / cqData present or is_form marker -> the job wants a questionnaire/gate:
      returns ("form_required", ...) so the caller falls back to the DOM flow.
    """
    code = resp.get("status")
    payload = resp.get("json")
    unknown = ("submission_unknown", "naukrigulf_unknown_result_after_submit")
    if not isinstance(payload, dict) or not isinstance(code, int) or not code:
        return unknown
    msg = str(payload.get("message") or "").strip().casefold().rstrip(".")
    if code != 200:
        return ("skipped", f"naukrigulf_api_{code}") if 400 <= code < 500 else unknown
    if "already applied" in msg:
        return "skipped", "already_applied"
    if payload.get("status") != 200:
        return unknown
    if payload.get("cqData") or payload.get("layerData") not in (None, False, {}, ""):
        return "form_required", "naukrigulf_form_required"
    if payload.get("layerCode") == 200 and msg == "you have applied on the job":
        return "submitted", "naukrigulf_api_receipt"
    return unknown


def apply_via_api(page: Any, job_id: str) -> dict[str, Any]:
    """Call NaukriGulf's apply API from the job page context (same session cookies)."""
    jid = str(job_id or "").split(":")[-1]
    try:
        return page.evaluate(_API_JS, [API_URL, jid, API_HEADERS]) or {}
    except Exception as exc:
        return {"status": 0, "json": {"message": f"api_exception {str(exc).splitlines()[0][:80]}"}}


def _find_apply_button(page: Any, timeout_s: float = 8.0) -> Any | None:
    """Poll for the Apply / Easy Apply button (the page hydrates after domcontentloaded)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            btn = page.locator("button:has-text('Easy Apply')").first
            if btn.count() and btn.is_visible():
                return btn
        except Exception:
            pass
        try:
            for b in page.locator("button").all():
                try:
                    if re.match(r"^\s*Apply(\s+now)?\s*$", (b.inner_text() or "").strip(), re.I) and b.is_visible():
                        return b
                except Exception:
                    continue
        except Exception:
            pass
        time.sleep(0.5)
    return None


def apply_from_queue(
    page: Any,
    queue_path: str | Path,
    answer_bank: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    send: bool = True,
    target: int = 100,
    csv_path: str | Path = "applications.csv",
    owner: str = "naukrigulf",
    answers_path: str = "logs/unknown_questions.json",
    stop_file: Path | str | None = None,
) -> dict[str, int]:
    """Apply to queued NaukriGulf jobs up to ``target`` confirmed submissions."""
    counts = {"submission_unknown": 0, "submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
    # Back off when NaukriGulf throttles us (network aborts) so the account isn't spammed.
    try:
        if COOLDOWN_PATH.exists():
            age = time.time() - COOLDOWN_PATH.stat().st_mtime
            if age < COOLDOWN_SECONDS:
                print(f"[naukrigulf] cooling down ({int(COOLDOWN_SECONDS - age)}s left) — skipping pass.", flush=True)
                return counts
    except Exception:
        pass
    consecutive_nav_errors = 0
    qp = Path(queue_path)
    if not qp.exists():
        print(f"[naukrigulf] no queue at {qp}", flush=True)
        return counts
    records = []
    for line in qp.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    done = get_submitted_job_ids("naukrigulf", str(csv_path))
    stop_path = Path("STOP")
    pause_path = Path("PAUSE")
    extra_stop = Path(stop_file) if stop_file else None
    # One ledger snapshot per pass: fast company-level prefilter so blocked queue entries are
    # skipped in microseconds without re-reading the CSV or opening pages. The authoritative
    # check is still claim_for_application() right before the API call.
    applied_ids: set[str] = set()
    attempted_ids: set[str] = set()
    try:
        _idx = company_guard._applied_index(csv_path)
        applied_ids = set(_idx["by_company_id"])
        attempted_ids = set(_idx["by_company_attempted"])
    except Exception:
        pass

    for rec in records:
        if counts["submitted"] >= target:
            break
        if stop_path.exists() or pause_path.exists() or (extra_stop and extra_stop.exists()):
            print("[naukrigulf] STOP/PAUSE file present — stopping.", flush=True)
            break
        job_id = str(rec.get("job_id") or "")
        title = str(rec.get("title") or "")
        company = str(rec.get("company") or "")
        url = str(rec.get("url") or "")
        if not url or job_id in done:
            continue
        years = 3
        try:
            years = int((profile or {}).get("yearsOfExperience") or 3)
        except Exception:
            years = 3

        # 0) fast ledger check — closed companies are skipped WITHOUT opening their page
        _ids = company_guard.company_identifiers(company, url)
        if _ids & applied_ids:
            pre_guard = company_guard.BLOCK_REASON
        else:
            pre_guard = company_guard.guard_reason(
                company, csv_path=csv_path, title=title, url=url, job_id=job_id, platform="naukrigulf",
            )
        if pre_guard:
            counts["skipped"] += 1
            log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                            status="skipped", reason=pre_guard, csv_path=str(csv_path))
            print(f"[NG skip] {title[:45]} @ {company[:20]} ({pre_guard})", flush=True)
            continue

        # 1) open the job page and run no-attempt eligibility checks before any claim/click
        try:
            time.sleep(random.uniform(1.5, 3.5))
            nav_ok, msg, page_url, pre_body = navigate_job_page(page, url)
        except Exception as exc:
            nav_ok, msg, page_url, pre_body = False, str(exc).splitlines()[0][:100], "", ""
        if not nav_ok:
            if is_login_page(page_url, ""):
                counts["skipped"] += 1
                log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                                status="skipped", reason="naukrigulf_login_required", csv_path=str(csv_path))
                print(f"[NG skip] {title[:45]} @ {company[:20]} (naukrigulf_login_required)", flush=True)
                continue
            counts["failed"] += 1
            log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                            status="failed", reason=f"naukrigulf_nav_error: {msg}", csv_path=str(csv_path))
            low_msg = msg.lower()
            if "has been closed" in low_msg or "targetclosed" in low_msg:
                # The tab/browser was closed by something else — caller reopens a page and retries.
                print("[naukrigulf] browser page closed mid-run — aborting pass.", flush=True)
                break
            if "net::err" in low_msg or "nav_error" in low_msg:
                consecutive_nav_errors += 1
                if consecutive_nav_errors >= 3:
                    try:
                        COOLDOWN_PATH.parent.mkdir(parents=True, exist_ok=True)
                        COOLDOWN_PATH.write_text(str(time.time()), encoding="utf-8")
                    except Exception:
                        pass
                    print("[naukrigulf] network errors — 15 min cooldown, aborting pass.", flush=True)
                    break
            continue
        consecutive_nav_errors = 0
        if not page_url:
            try:
                page_url = str(page.url or "")
            except Exception:
                page_url = ""
        if is_login_page(page_url, pre_body):
            counts["skipped"] += 1
            log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                            status="skipped", reason="naukrigulf_login_required", csv_path=str(csv_path))
            print(f"[NG skip] {title[:45]} @ {company[:20]} (naukrigulf_login_required)", flush=True)
            continue
        elig = eligibility_skip_reason(pre_body, years)
        if elig:
            counts["skipped"] += 1
            log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                            status="skipped", reason=elig, csv_path=str(csv_path))
            print(f"[NG pre-skip] {title[:42]} @ {company[:20]} ({elig})", flush=True)
            continue

        gate_reason = company_guard.claim_for_application(
            company, csv_path=csv_path, owner=owner, title=title, url=url, job_id=job_id, platform="naukrigulf",
        )
        if gate_reason:
            counts["skipped"] += 1
            log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                            status="skipped", reason=gate_reason, csv_path=str(csv_path))
            print(f"[NG skip] {title[:45]} @ {company[:20]} ({gate_reason})", flush=True)
            continue

        if not send:
            counts["dry_run"] += 1
            company_guard.release_company(company, csv_path=str(csv_path), title=title, url=url, job_id=job_id)
            log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                            status="dry_run", reason="send_disabled", csv_path=str(csv_path))
            continue

        status, reason = "failed", ""
        try:
            # API-first: POST /spapply/jobapplier/apply/v2 from the job page context.
            api_resp = apply_via_api(page, job_id)
            status, reason = classify_api_result(api_resp)
            if status == "form_required":
                # Questionnaire / gate job → fall back to the DOM apply flow.
                btn = _find_apply_button(page)
                if btn is None:
                    status, reason = "skipped", "no_apply_button"
                else:
                    btn.click(force=True)
                    status, reason = "skipped", "naukrigulf_no_confirmation"
                    for _ in range(6):
                        page.wait_for_timeout(1000)
                        body = page.locator("body").first.inner_text(timeout=5000)
                        status, reason = classify_apply_result(page.url, body)
                        if status == "gate":
                            status, reason = "skipped", "naukrigulf_profile_gate_not_passed"
                            break
                        if status in ("submitted",):
                            break
        except Exception as exc:
            status, reason = "failed", f"naukrigulf_exception: {str(exc).splitlines()[0][:120]}"

        if status not in ("submitted", "submission_unknown"):
            company_guard.release_company(company, csv_path=str(csv_path), title=title, url=url, job_id=job_id)
        key = status if status in counts else "failed"
        counts[key] += 1
        log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                        status=status, reason=reason, csv_path=str(csv_path))
        print(f"[NG sent={counts['submitted']}/{target} skip={counts['skipped']} fail={counts['failed']}] "
              f"{status}: {title[:45]} @ {company[:22]} ({reason[:40]})", flush=True)
    return counts
