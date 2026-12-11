"""Standardized platform driver protocol & result contracts for MK Auto Apply.

Every job board module under ``core/platforms/<name>/`` separates:
1. Discovery (``search_jobs``): scrape or paginate listings into normalized dicts.
2. Safety / Anti-bot Detection: halt immediately on CAPTCHA / Cloudflare / DataDome.
3. Eligibility Gate: skip already-applied, offsite ATS, or hard blockers with zero scoring.
4. Form / API Replay: answer screening questions via ``core.common.answers`` + ``profile.json``.
5. Execution & Audit: emit standardized result dicts logged to ``applications.csv`` & ``QueueState``.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, TypedDict

from playwright.sync_api import Page

ApplyStatus = Literal["ready", "submitted", "skipped", "failed"]


class ApplyResult(TypedDict, total=False):
    """Normalized return shape from every platform ``apply_to_job`` call."""

    status: ApplyStatus
    reason: str
    application_id: str
    url: str
    company: str
    payload: dict[str, Any] | None


class PlatformDriver(Protocol):
    """Minimal contract every new platform driver must implement."""

    def extract_job_id_from_url(self, url: str) -> str | None:
        """Extract a stable platform job identifier from a listing URL."""

    def apply_to_job(
        self,
        page: Page,
        target: str,
        answer_bank: dict[str, str],
        **kwargs: Any,
    ) -> ApplyResult:
        """Execute dry-run check or live submission for one listing."""
