"""Optional Firecrawl adapter for employer career-page discovery (disabled by default).

Safety posture:
  * ``firecrawl_enabled = false`` by default; requires ``MK_ENABLE_FIRECRAWL=1`` *and*
    ``FIRECRAWL_API_KEY`` in the environment.
  * Only public employer/vacancy URLs are sent — never candidate résumés, profiles, answers,
    cookies, session tokens or application evidence (``_assert_public_payload``).
  * Private/loopback hosts are rejected before any request (SSRF guard).
  * The AGPL-3.0 Firecrawl server is NOT bundled or imported; this is only an HTTP client to
    the hosted API (or a user-configured self-hosted endpoint). See docs/DEPENDENCY-DECISIONS.md.
  * Request/credit accounting is returned per call for the dashboard.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
    is_public_http_url,
)

DEFAULT_BASE_URL = "https://api.firecrawl.dev"
CAREER_HINTS = ("career", "careers", "jobs", "job", "openings", "vacancies", "join-us", "joinus", "hiring")
_FORBIDDEN_KEYS = {"resume", "cv", "answers", "cookie", "cookies", "token", "password", "profile", "candidate"}

# Rough public list pricing placeholder used only for reporting; never used for billing.
DEFAULT_COST_PER_CREDIT_USD = 0.0


@dataclass
class MapResult:
    url: str
    urls: list[str] = field(default_factory=list)
    career_urls: list[str] = field(default_factory=list)
    credits_used: int = 0
    cost_usd: float = 0.0
    error: str = ""
    http_status: int | None = None
    elapsed_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "urls": self.urls,
            "career_urls": self.career_urls,
            "credits_used": self.credits_used,
            "cost_usd": self.cost_usd,
            "error": self.error,
            "http_status": self.http_status,
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


def career_url_filter(urls: list[str]) -> list[str]:
    out: list[str] = []
    for url in urls:
        low = (url or "").lower()
        if any(h in low for h in CAREER_HINTS) and url not in out:
            out.append(url)
    return out


def _assert_public_payload(payload: dict[str, Any]) -> None:
    """Refuse payloads that could contain candidate PII/secrets (only public URLs allowed)."""
    for key in payload:
        if str(key).lower() in _FORBIDDEN_KEYS:
            raise ValueError(f"firecrawl payload must not include candidate field {key!r}")
    url = str(payload.get("url") or "")
    ok, reason = is_public_http_url(url)
    if not ok:
        raise ValueError(f"firecrawl_public_url_required:{reason}")


class FirecrawlProvider(DiscoveryProvider):
    capabilities = ProviderCapabilities(
        name="firecrawl",
        version="1.0.0",
        kind="external",
        requires_browser=False,
        requires_auth=False,
        requires_credentials=True,
        network=True,
        enabled_by_default=False,
        description="Optional hosted Firecrawl map/career-page discovery for difficult public career sites.",
    )

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        requester: Callable[..., Any] | None = None,
        timeout: float = 25.0,
        cost_per_credit_usd: float = DEFAULT_COST_PER_CREDIT_USD,
    ):
        self._enabled_override = enabled
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._requester = requester
        self.timeout = timeout
        self.cost_per_credit_usd = cost_per_credit_usd

    def enabled(self) -> bool:
        if self._enabled_override is not None:
            return bool(self._enabled_override)
        return os.environ.get("MK_ENABLE_FIRECRAWL", "").strip().lower() in {"1", "true", "yes"}

    def api_key(self) -> str:
        return self._api_key if self._api_key is not None else os.environ.get("FIRECRAWL_API_KEY", "")

    def available(self) -> tuple[bool, str]:
        if not self.enabled():
            return False, "disabled_by_default (set MK_ENABLE_FIRECRAWL=1 to enable)"
        if not self.api_key():
            return False, "missing_credentials (FIRECRAWL_API_KEY)"
        return True, "ready"

    def map_site(self, url: str, *, search: str | None = None) -> MapResult:
        """Map a public site to URLs, filtered to career-related paths."""
        started = time.time()
        result = MapResult(url=url)
        ok, reason = is_public_http_url(url)
        if not ok:
            result.error = f"blocked_url:{reason}"
            result.elapsed_sec = time.time() - started
            return result
        if not self.enabled():
            result.error = "provider_disabled"
            result.elapsed_sec = time.time() - started
            return result
        if not self.api_key():
            result.error = "missing_credentials"
            result.elapsed_sec = time.time() - started
            return result
        body: dict[str, Any] = {"url": url}
        if search:
            body["search"] = str(search)[:120]
        _assert_public_payload(body)
        headers = {"Authorization": f"Bearer {self.api_key()}", "Content-Type": "application/json"}
        endpoint = f"{self.base_url}/v1/map"
        try:
            if self._requester is not None:
                resp = self._requester(endpoint, body=body, headers=headers, timeout=self.timeout)
                status = int(getattr(resp, "status_code", 200))
                payload = resp.json() if hasattr(resp, "json") else json.loads(str(resp))
            else:
                import httpx

                with httpx.Client(timeout=self.timeout) as client:
                    r = client.post(endpoint, json=body, headers=headers)
                    status = r.status_code
                    payload = r.json() if r.content else {}
            result.http_status = status
            if status >= 400:
                result.error = f"http_{status}"
                return result
            data = payload.get("data") if isinstance(payload, dict) else None
            links = (data or {}).get("links") if isinstance(data, dict) else None
            urls = [str(l.get("url") or l) if isinstance(l, dict) else str(l) for l in (links or [])]
            result.urls = [u for u in urls if u]
            result.career_urls = career_url_filter(result.urls)
            result.credits_used = int(payload.get("creditsUsed") or payload.get("credits_used") or (data or {}).get("creditsUsed") or 0) if isinstance(payload, dict) else 0
            result.cost_usd = round(result.credits_used * self.cost_per_credit_usd, 4)
            return result
        except Exception as exc:  # noqa: BLE001 - external provider is best effort
            result.error = f"{type(exc).__name__}: {exc}"
            return result
        finally:
            result.elapsed_sec = time.time() - started

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        """Map-only discovery: returns career URLs in stats (no job rows fabricated)."""
        started = time.time()
        result = self._result(request, provider=self.capabilities.name, started=started)
        mapped = self.map_site(request.url, search=str(request.extra.get("search") or "") or None)
        if mapped.error:
            result.errors.append(mapped.error)
        result.stats = {"map": mapped.to_dict()}
        result.elapsed_sec = time.time() - started
        return result
