"""Provider contract shared by every MK AutoApply discovery provider."""

from __future__ import annotations

import ipaddress
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

from core.discovery.schema import NormalizedJob


@dataclass(frozen=True)
class ProviderCapabilities:
    """Self-description used by the router, dashboard and ``mk doctor``."""

    name: str
    version: str
    kind: str  # official_api | http | html | browser | external
    discovery: bool = True
    application: bool = False
    requires_browser: bool = False
    requires_auth: bool = False
    requires_credentials: bool = False
    network: bool = True
    cost_per_request_usd: float = 0.0
    supports_adaptive_extraction: bool = False
    enabled_by_default: bool = True
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "discovery": self.discovery,
            "application": self.application,
            "requires_browser": self.requires_browser,
            "requires_auth": self.requires_auth,
            "requires_credentials": self.requires_credentials,
            "network": self.network,
            "cost_per_request_usd": self.cost_per_request_usd,
            "supports_adaptive_extraction": self.supports_adaptive_extraction,
            "enabled_by_default": self.enabled_by_default,
            "description": self.description,
        }


@dataclass
class DiscoveryRequest:
    """Provider-agnostic discovery request."""

    kind: str  # ats_boards | json_feed | html_listing
    url: str = ""
    boards: list[dict[str, str]] = field(default_factory=list)
    title_keywords: list[str] | None = None
    profile: str = ""
    base_url: str = ""
    max_items: int = 500
    allow_local: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class DiscoveryResult:
    provider: str
    jobs: list[NormalizedJob] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)
    elapsed_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "jobs": [j.to_dict() for j in self.jobs],
            "errors": list(self.errors),
            "stats": dict(self.stats),
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


class DiscoveryProvider:
    """Base class; subclasses override ``discover`` and optionally availability checks."""

    capabilities: ProviderCapabilities

    def available(self) -> tuple[bool, str]:
        return True, "ready"

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:  # pragma: no cover - interface
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        ok, reason = self.available()
        out = self.capabilities.to_dict()
        out["available"] = ok
        out["availability_reason"] = reason
        return out

    # -- helpers -----------------------------------------------------------------
    @staticmethod
    def _result(request: DiscoveryRequest, *, provider: str, started: float) -> DiscoveryResult:
        return DiscoveryResult(provider=provider, started_at=started, elapsed_sec=time.time() - started)


_HOST_BLOCKLIST = ("localhost", "metadata.google.internal")


def is_public_http_url(url: str, *, allow_local: bool = False) -> tuple[bool, str]:
    """Reject non-HTTP schemes and private/loopback/link-local hosts (SSRF guard)."""
    try:
        parsed = urlparse(str(url or "").strip())
    except ValueError:
        return False, "unparseable_url"
    if parsed.scheme not in ("http", "https"):
        return False, f"unsupported_scheme:{parsed.scheme}"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "missing_host"
    if host in _HOST_BLOCKLIST:
        return (True, "local_allowed") if allow_local else (False, "local_host_blocked")
    if allow_local and host in {"127.0.0.1", "::1"}:
        return True, "local_allowed"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, "private_ip_blocked"
        return True, "ok"
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return True, "unresolved_but_public_syntax"  # fetch will fail cleanly later
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, f"resolves_to_private:{addr}"
    return True, "ok"


def fetch_url_with_httpx(
    url: str,
    *,
    timeout: float = 20.0,
    headers: dict[str, str] | None = None,
    allow_local: bool = False,
    max_bytes: int = 2_000_000,
    requester: Callable[..., Any] | None = None,
) -> tuple[str, str]:
    """Fetch a public page/feed with httpx (requests fallback). Returns (text, content_type)."""
    ok, reason = is_public_http_url(url, allow_local=allow_local)
    if not ok:
        raise ValueError(f"blocked_url:{reason}")
    hdrs = {"User-Agent": "Mozilla/5.0 (compatible; MKAutoApply-Discovery/1.0)", "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    if requester is not None:
        resp = requester(url, headers=hdrs, timeout=timeout)
        text = resp.text if hasattr(resp, "text") else str(resp)
        ctype = ""
        if hasattr(resp, "headers"):
            ctype = str(resp.headers.get("content-type", "") or "")
        return text[:max_bytes], ctype
    try:
        import httpx  # type: ignore

        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            resp = client.get(url, headers=hdrs)
            resp.raise_for_status()
            return resp.text[:max_bytes], str(resp.headers.get("content-type", ""))
    except ImportError:
        import requests

        resp = requests.get(url, headers=hdrs, timeout=timeout)
        resp.raise_for_status()
        return resp.text[:max_bytes], str(resp.headers.get("content-type", ""))
