"""NaukriGulf (Dubai / Gulf) Easy-Apply driver.

Queue: ``queue/portal_naukrigulf.jsonl`` (records written by
``scripts/tools/discover_naukrigulf.py``).

Per job, in the logged-in persistent Chrome session:
  1. mandatory company guard + per-company claim (one company = one application/attempt);
  2. open the job page and click its ``Easy Apply`` / ``Apply`` button;
  3. classify the result page:
       - "You have successfully applied to '…'"  → submitted
       - NaukriGulf's profile-completion gate (``register/page1?applyNotReady=1``) →
         fill the gate (employed / gender / nationality) and submit it, then re-classify;
       - anything else (e.g. the "Similar Jobs" redirect) → skipped with an honest reason;
  4. ledger row for every attempt; release the claim when not submitted.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from core.common import company_guard
from core.common.logger import get_submitted_job_ids, log_application

SUBMITTED_MARKER = "successfully applied"


def classify_apply_result(url: str, body_text: str) -> tuple[str, str]:
    """Map the post-click page to (status, reason)."""
    low_url = (url or "").lower()
    low = (body_text or "").lower()
    if SUBMITTED_MARKER in low:
        return "submitted", "naukrigulf_success"
    if "applynotready" in low_url or "/register/page1" in low_url:
        return "gate", "profile_gate"
    if "already applied" in low or "you have applied" in low:
        return "skipped", "already_applied"
    if "simjobs" in low_url:
        return "skipped", "naukrigulf_not_eligible_or_unconfirmed"
    return "skipped", "naukrigulf_no_confirmation"


def complete_profile_gate(page: Any) -> bool:
    """Fill NaukriGulf's "complete profile to apply" gate and submit it."""
    try:
        page.get_by_text("Yes, I am employed", exact=False).first.click(force=True)
    except Exception:
        pass
    try:
        el = page.get_by_text("Male", exact=True).first
        if el.count():
            el.click(force=True)
    except Exception:
        pass
    try:
        nat = page.locator("input#nationality")
        if nat.count() and not nat.input_value():
            nat.click(force=True)
            nat.fill("India")
            page.wait_for_timeout(700)
            opt = page.locator("[role=treeitem]:visible, li:visible").filter(has_text="Indian").first
            if opt.count():
                opt.click(force=True)
    except Exception:
        pass
    try:
        btn = page.locator("button:has-text('Complete Profile')").first
        if btn.count():
            btn.click(force=True)
            page.wait_for_timeout(4500)
            return True
    except Exception:
        pass
    return False


def _find_apply_button(page: Any) -> Any | None:
    try:
        btn = page.locator("button:has-text('Easy Apply')").first
        if btn.count():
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
) -> dict[str, int]:
    """Apply to queued NaukriGulf jobs up to ``target`` confirmed submissions."""
    counts = {"submitted": 0, "skipped": 0, "failed": 0, "dry_run": 0}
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

    for rec in records:
        if counts["submitted"] >= target:
            break
        if stop_path.exists():
            print("[naukrigulf] STOP file present — stopping.", flush=True)
            break
        job_id = str(rec.get("job_id") or "")
        title = str(rec.get("title") or "")
        company = str(rec.get("company") or "")
        url = str(rec.get("url") or "")
        if not url or job_id in done:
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
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            btn = _find_apply_button(page)
            if btn is None:
                status, reason = "skipped", "no_apply_button"
            else:
                btn.click(force=True)
                page.wait_for_timeout(3500)
                body = page.locator("body").first.inner_text(timeout=5000)
                status, reason = classify_apply_result(page.url, body)
                if status == "gate":
                    if complete_profile_gate(page):
                        body = page.locator("body").first.inner_text(timeout=5000)
                        status, reason = classify_apply_result(page.url, body)
                    if status == "gate":
                        status, reason = "skipped", "naukrigulf_profile_gate_not_passed"
        except Exception as exc:
            status, reason = "failed", f"naukrigulf_exception: {str(exc).splitlines()[0][:120]}"

        if status != "submitted":
            company_guard.release_company(company, csv_path=str(csv_path), title=title, url=url, job_id=job_id)
        key = status if status in counts else "failed"
        counts[key] += 1
        log_application(platform="naukrigulf", job_id=job_id, title=title, company=company, url=url,
                        status=status, reason=reason, csv_path=str(csv_path))
        print(f"[NG sent={counts['submitted']}/{target} skip={counts['skipped']} fail={counts['failed']}] "
              f"{status}: {title[:45]} @ {company[:22]} ({reason[:40]})", flush=True)
    return counts
