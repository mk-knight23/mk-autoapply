"""LinkedIn Easy Apply search and modal automation driver."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from playwright.sync_api import Error as PlaywrightError, Locator, Page

from core.common.lifecycle import paused_before_submit
from core.common import evidence
from core.common.answers import lookup, record_unknown
from core.common.lifecycle import capture_submission_baseline, verify_post_submit_outcome
from core.common.logger import get_logger, log_health

logger = get_logger(__name__)

_PROFILE_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "firstName": ("first name", "given name", "fname", "first_name"),
    "lastName": ("last name", "family name", "lname", "surname", "last_name"),
    "fullName": ("full name", "your name"),
    "email": ("email", "e-mail"),
    "phone": ("phone", "mobile", "cell"),
    "city": ("city", "location", "town"),
    "linkedin": ("linkedin",),
    "github": ("github",),
    "website": ("website", "portfolio", "personal site"),
    "yearsOfExperience": ("years of experience", "total experience"),
}


def search_easy_apply(
    page: Page,
    keywords: str,
    location: str,
    max_pages: int = 5,
) -> list[str]:
    """Return deduplicated LinkedIn Easy Apply job IDs using the f_AL=true / f_LF=f_AL filter."""
    job_ids: list[str] = []
    seen: set[str] = set()

    for page_idx in range(max(1, int(max_pages))):
        params = urlencode(
            {
                "keywords": keywords,
                "location": location,
                "f_AL": "true",
                "f_LF": "f_AL",
                "start": page_idx * 25,
            }
        )
        url = f"https://www.linkedin.com/jobs/search/?{params}"
        logger.info("Searching LinkedIn Easy Apply page %d: %s", page_idx + 1, url)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)

        try:
            page.wait_for_selector("[data-occludable-job-id], [data-job-id], a[href*='/jobs/view/']", timeout=10000)
        except Exception:
            logger.warning("No LinkedIn job cards found on page %d; stopping.", page_idx + 1)
            break

        found: list[str] = page.evaluate(
            """
            () => {
              const ids = [];
              const seen = new Set();
              const nodes = document.querySelectorAll('[data-occludable-job-id], [data-job-id], a[href*="/jobs/view/"]');
              for (const el of nodes) {
                let id = el.getAttribute('data-occludable-job-id') || el.getAttribute('data-job-id') || '';
                if (!id) {
                  const href = el.getAttribute('href') || '';
                  const m = href.match(/\\/jobs\\/view\\/(\\d+)/);
                  if (m) id = m[1];
                }
                if (id && !seen.has(id)) {
                  seen.add(id);
                  ids.push(id);
                }
              }
              return ids;
            }
            """
        )

        new_count = 0
        for job_id in found:
            if job_id not in seen:
                seen.add(job_id)
                job_ids.append(job_id)
                new_count += 1

        if new_count == 0:
            break

    return job_ids


def _match_profile_value(label_text: str, profile: dict[str, Any]) -> str | None:
    """Match an input label against known profile keys."""
    lowered = label_text.lower()
    for key, keywords in _PROFILE_FIELD_MAP.items():
        if any(kw in lowered for kw in keywords):
            val = str(profile.get(key) or profile.get(key.lower()) or "").strip()
            if val:
                return val
    return None


def _fill_modal_step(
    modal: Locator,
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    answers_path: str | None,
) -> tuple[bool, str]:
    """Fill visible form controls inside the current LinkedIn Easy Apply modal step."""
    file_inputs = modal.locator('input[type="file"]')
    resume_path = str(profile.get("resumePath") or profile.get("resume_path") or "").strip()
    for idx in range(file_inputs.count()):
        file_input = file_inputs.nth(idx)
        is_required = file_input.get_attribute("required") is not None
        if resume_path and Path(resume_path).exists():
            file_input.set_input_files(str(Path(resume_path).resolve()))
        elif is_required:
            return False, "manual_upload_required"

    text_fields = modal.locator(
        'input[type="text"], input[type="tel"], input[type="email"], input[type="number"], input:not([type]), textarea'
    )
    for idx in range(text_fields.count()):
        field = text_fields.nth(idx)
        if not field.is_visible():
            continue
        if (field.input_value() or "").strip():
            continue

        field_id = field.get_attribute("id") or ""
        label_text = field.get_attribute("aria-label") or field.get_attribute("placeholder") or ""
        if not label_text and field_id:
            lbl = modal.locator(f'label[for="{field_id}"]')
            if lbl.count() > 0:
                label_text = (lbl.first.inner_text() or "").strip()

        if not label_text:
            continue

        value = _match_profile_value(label_text, profile) or lookup(label_text, answer_bank)
        if value is not None:
            field.fill(value)
        else:
            record_unknown(label_text, answer_bank, path=answers_path)

    selects = modal.locator("select")
    for idx in range(selects.count()):
        sel = selects.nth(idx)
        if not sel.is_visible():
            continue
        sel_id = sel.get_attribute("id") or ""
        label_text = sel.get_attribute("aria-label") or ""
        if not label_text and sel_id:
            lbl = modal.locator(f'label[for="{sel_id}"]')
            if lbl.count() > 0:
                label_text = (lbl.first.inner_text() or "").strip()
        if not label_text:
            continue
        ans = lookup(label_text, answer_bank)
        if ans:
            try:
                sel.select_option(label=ans)
            except Exception:
                pass
        else:
            record_unknown(label_text, answer_bank, path=answers_path)

    fieldsets = modal.locator("fieldset")
    for idx in range(fieldsets.count()):
        fs = fieldsets.nth(idx)
        if not fs.is_visible():
            continue
        legend = fs.locator("legend, span[data-test-form-builder-radio-button-form-component__title]").first
        if legend.count() == 0:
            continue
        q_text = (legend.inner_text() or "").strip()
        if not q_text:
            continue
        ans = lookup(q_text, answer_bank)
        if not ans:
            record_unknown(q_text, answer_bank, path=answers_path)
            continue
        radio_labels = fs.locator("label")
        for r_idx in range(radio_labels.count()):
            lbl = radio_labels.nth(r_idx)
            if (lbl.inner_text() or "").strip().lower() == ans.strip().lower():
                lbl.click()
                break

    return True, ""


def apply_easy_apply(
    page: Page,
    job_id: str,
    answer_bank: dict[str, str],
    profile: dict[str, Any] | None = None,
    send: bool = False,
    answers_path: str | None = "answers.json",
    max_steps: int = 10,
) -> dict[str, Any]:
    """Open a LinkedIn job listing, detect already-applied/pauses, step modal, and submit."""
    profile = profile or {}
    job_url = f"https://www.linkedin.com/jobs/view/{job_id}/"
    try:
        page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)

        already_applied = (
            page.locator('[data-test-applied-badge], .jobs-s-apply__applied-date, span:has-text("Applied")').count() > 0
            and page.locator('button:has-text("Easy Apply")').count() == 0
        )
        if already_applied:
            return {
                "status": "skipped",
                "reason": "already_applied",
                "application_id": "",
                "url": job_url,
            }

        easy_btn = page.locator('button:has-text("Easy Apply")').first
        if easy_btn.count() == 0:
            return {
                "status": "skipped",
                "reason": "Easy Apply button not found",
                "application_id": "",
                "url": job_url,
            }

        easy_btn.click()
        modal = page.locator('[data-test-modal], .jobs-easy-apply-modal').first
        try:
            modal.wait_for(state="visible", timeout=8000)
        except Exception:
            # Check if LinkedIn displayed a rate-limit pause banner
            body_text = (page.content() or "").lower()
            if "limit" in body_text or "try again tomorrow" in body_text:
                log_health("linkedin", "easy_apply_pause_detected", job_url)
                return {
                    "status": "skipped",
                    "reason": "easy_apply_pause_detected",
                    "application_id": "",
                    "url": job_url,
                }
            raise

        for _step in range(max_steps):
            ok, skip_reason = _fill_modal_step(
                modal=modal,
                answer_bank=answer_bank,
                profile=profile,
                answers_path=answers_path,
            )
            if not ok:
                return {
                    "status": "skipped",
                    "reason": skip_reason,
                    "application_id": "",
                    "url": job_url,
                }

            submit_btn = modal.locator('button:has-text("Submit application")')
            if submit_btn.count() > 0 and submit_btn.first.is_visible():
                if not send:
                    return {
                        "status": "ready",
                        "reason": "dry_run",
                        "application_id": "",
                        "url": job_url,
                    }
                baseline = capture_submission_baseline(page, page)
                try:
                    if paused_before_submit(page):
                        return {"status": "skipped", "reason": "paused_before_submit", "url": page.url, "application_id": ""}
                    submit_btn.first.click()
                except PlaywrightError as exc:
                    logger.warning("LinkedIn submit click outcome unknown (%s)", type(exc).__name__)
                    return {
                        "status": "submission_unknown",
                        "reason": "linkedin_no_confirmation",
                        "application_id": "",
                        "url": job_url,
                    }
                status, reason = verify_post_submit_outcome(
                    page,
                    page,
                    baseline,
                    platform="linkedin",
                    poll_attempts=3,
                    poll_interval_ms=800,
                )
                if status == "submitted":
                    evidence.save_submission_evidence(page, job_url, "linkedin", "linkedin_submitted")
                return {
                    "status": status,
                    "reason": "" if status == "submitted" else reason,
                    "application_id": str(job_id) if status == "submitted" else "",
                    "url": job_url,
                }

            next_btn = modal.locator(
                'button:has-text("Next"), button:has-text("Review"), button[aria-label*="Continue"]'
            )
            if next_btn.count() > 0 and next_btn.first.is_visible():
                next_btn.first.click()
                time.sleep(1.0)
            else:
                break

        return {
            "status": "skipped",
            "reason": "modal_incomplete_or_exceeded_steps",
            "application_id": "",
            "url": job_url,
        }
    except Exception as exc:
        logger.error("LinkedIn Easy Apply failed for %s: %s", job_id, exc)
        return {
            "status": "failed",
            "reason": str(exc),
            "application_id": "",
            "url": job_url,
        }
