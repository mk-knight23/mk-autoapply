"""Pooled HTTP client with atomic on-disk ETag / Last-Modified (304) conditional caching.

Shared by browserless ATS board scrapers, remote feed fetchers, direct career probes,
and HTTPX discovery providers. Enforces the SSRF public-URL guard on both the request
URL and any resolved redirect target. No credentials or candidate PII are cached here.
"""

from __future__ import annotations

import atexit
import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.common.filelock import locked_path
from core.discovery.providers.base import is_public_http_url

DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; MKAutoApply-Discovery/1.0)"
_DEFAULT_MAX_CACHE_ENTRIES = 600
_DEFAULT_MAX_BODY_BYTES = 1_000_000

_CLIENT_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_HTTPX_CLIENT: Any = None
_REQUESTS_SESSION: Any = None
_CURL_SESSION: Any = None
_MEM_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOADED_PATH: Path | None = None


@dataclass
class CachedResponse:
    """Uniform lightweight HTTP response wrapper compatible with requests/httpx callers."""

    status_code: int
    text: str
    content_type: str = ""
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    from_cache: bool = False
    not_modified: bool = False

    def json(self) -> Any:
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code} for {self.url}")


def default_http_cache_path() -> Path:
    log_dir = os.environ.get("MK_LOG_DIR", "").strip()
    base = Path(log_dir) if log_dir else Path("logs")
    return base / "http_cache.json"


def _get_httpx_client() -> Any:
    global _HTTPX_CLIENT
    with _CLIENT_LOCK:
        if _HTTPX_CLIENT is None:
            import httpx

            _HTTPX_CLIENT = httpx.Client(
                follow_redirects=True,
                timeout=20.0,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
                headers={"User-Agent": DEFAULT_USER_AGENT},
            )
        return _HTTPX_CLIENT


def _get_requests_session() -> Any:
    global _REQUESTS_SESSION
    with _CLIENT_LOCK:
        if _REQUESTS_SESSION is None:
            import requests

            sess = requests.Session()
            sess.headers.update({"User-Agent": DEFAULT_USER_AGENT})
            _REQUESTS_SESSION = sess
        return _REQUESTS_SESSION


def _get_curl_session() -> Any:
    global _CURL_SESSION
    with _CLIENT_LOCK:
        if _CURL_SESSION is None:
            from curl_cffi import requests as curl_requests

            _CURL_SESSION = curl_requests.Session(impersonate="chrome124")
        return _CURL_SESSION


def close_shared_clients() -> None:
    """Release pooled HTTP connections cleanly (used at exit and in tests)."""
    global _HTTPX_CLIENT, _REQUESTS_SESSION, _CURL_SESSION
    with _CLIENT_LOCK:
        for obj in (_HTTPX_CLIENT, _REQUESTS_SESSION, _CURL_SESSION):
            if obj is None:
                continue
            try:
                obj.close()
            except Exception:
                pass
        _HTTPX_CLIENT = None
        _REQUESTS_SESSION = None
        _CURL_SESSION = None


atexit.register(close_shared_clients)


def _load_cache_locked(path: Path) -> dict[str, dict[str, Any]]:
    global _MEM_CACHE, _CACHE_LOADED_PATH
    if _CACHE_LOADED_PATH == path and _MEM_CACHE:
        return _MEM_CACHE
    if not path.exists():
        _MEM_CACHE = {}
        _CACHE_LOADED_PATH = path
        return _MEM_CACHE
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        entries = raw.get("entries") if isinstance(raw, dict) else {}
        _MEM_CACHE = dict(entries) if isinstance(entries, dict) else {}
    except Exception:
        _MEM_CACHE = {}
    _CACHE_LOADED_PATH = path
    return _MEM_CACHE


def _save_cache_locked(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    if len(entries) > _DEFAULT_MAX_CACHE_ENTRIES:
        ordered = sorted(
            entries.items(),
            key=lambda kv: float((kv[1] or {}).get("cached_at") or 0.0),
            reverse=True,
        )[:_DEFAULT_MAX_CACHE_ENTRIES]
        entries = dict(ordered)
        global _MEM_CACHE
        _MEM_CACHE = entries
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp.write_text(
        json.dumps({"version": 1, "entries": entries}, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def reset_cache_memory() -> None:
    """Clear in-process cache dict (useful when tests swap MK_LOG_DIR or tmp paths)."""
    global _MEM_CACHE, _CACHE_LOADED_PATH
    with _CACHE_LOCK:
        _MEM_CACHE = {}
        _CACHE_LOADED_PATH = None


def get_cache_stats(cache_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(cache_path) if cache_path else default_http_cache_path()
    with _CACHE_LOCK:
        entries = _load_cache_locked(path)
        total_hits = sum(int((v or {}).get("hits") or 0) for v in entries.values())
        total_304 = sum(int((v or {}).get("not_modified_hits") or 0) for v in entries.values())
        return {
            "entries": len(entries),
            "cache_hits": total_hits,
            "not_modified_304": total_304,
            "path": str(path),
        }


def _raw_http_get(
    url: str,
    *,
    timeout: float,
    headers: dict[str, str],
    prefer_curl: bool = False,
    allow_redirects: bool = True,
    requester: Callable[..., Any] | None = None,
) -> CachedResponse:
    if requester is not None:
        resp = requester(url, headers=headers, timeout=timeout)
        hdrs = {str(k).lower(): str(v) for k, v in (getattr(resp, "headers", None) or {}).items()}
        return CachedResponse(
            status_code=int(getattr(resp, "status_code", 200) or 200),
            text=str(getattr(resp, "text", "") or ""),
            content_type=str(hdrs.get("content-type", "")),
            url=str(getattr(resp, "url", "") or url),
            headers=hdrs,
        )

    if prefer_curl:
        try:
            sess = _get_curl_session()
            r = sess.get(url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)
            hdrs = {str(k).lower(): str(v) for k, v in (getattr(r, "headers", None) or {}).items()}
            return CachedResponse(
                status_code=int(r.status_code),
                text=str(getattr(r, "text", "") or ""),
                content_type=str(hdrs.get("content-type", "")),
                url=str(getattr(r, "url", "") or url),
                headers=hdrs,
            )
        except Exception:
            pass

    try:
        client = _get_httpx_client()
        r = client.get(url, headers=headers, timeout=timeout, follow_redirects=allow_redirects)
        hdrs = {str(k).lower(): str(v) for k, v in r.headers.items()}
        return CachedResponse(
            status_code=int(r.status_code),
            text=r.text,
            content_type=str(hdrs.get("content-type", "")),
            url=str(r.url or url),
            headers=hdrs,
        )
    except ImportError:
        sess = _get_requests_session()
        r = sess.get(url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)
        hdrs = {str(k).lower(): str(v) for k, v in r.headers.items()}
        return CachedResponse(
            status_code=int(r.status_code),
            text=r.text,
            content_type=str(hdrs.get("content-type", "")),
            url=str(r.url or url),
            headers=hdrs,
        )
    except Exception:
        if not prefer_curl:
            try:
                sess = _get_curl_session()
                r = sess.get(url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)
                hdrs = {str(k).lower(): str(v) for k, v in (getattr(r, "headers", None) or {}).items()}
                return CachedResponse(
                    status_code=int(r.status_code),
                    text=str(getattr(r, "text", "") or ""),
                    content_type=str(hdrs.get("content-type", "")),
                    url=str(getattr(r, "url", "") or url),
                    headers=hdrs,
                )
            except Exception:
                pass
        raise


def pooled_get(
    url: str,
    *,
    timeout: float = 20.0,
    headers: dict[str, str] | None = None,
    allow_local: bool = False,
    max_bytes: int = 2_000_000,
    prefer_curl: bool = False,
    allow_redirects: bool = True,
    requester: Callable[..., Any] | None = None,
) -> CachedResponse:
    """SSRF-guarded pooled HTTP GET (no disk caching)."""
    ok, reason = is_public_http_url(url, allow_local=allow_local)
    if not ok:
        raise ValueError(f"blocked_url:{reason}")
    hdrs = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    resp = _raw_http_get(
        url,
        timeout=timeout,
        headers=hdrs,
        prefer_curl=prefer_curl,
        allow_redirects=allow_redirects,
        requester=requester,
    )
    if resp.url and resp.url != url and not allow_local:
        ok_dest, reason_dest = is_public_http_url(resp.url, allow_local=False)
        if not ok_dest:
            raise ValueError(f"blocked_redirect_url:{reason_dest}")
    resp.text = resp.text[:max_bytes]
    return resp


def cached_get(
    url: str,
    *,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
    allow_local: bool = False,
    ttl_sec: float = 300.0,
    use_cache: bool = True,
    prefer_curl: bool = False,
    max_bytes: int = 2_000_000,
    cache_path: str | Path | None = None,
    requester: Callable[..., Any] | None = None,
) -> CachedResponse:
    """Pooled HTTP GET with fresh-TTL short-circuit and conditional ETag / Last-Modified 304 support."""
    if not use_cache:
        return pooled_get(
            url,
            timeout=timeout,
            headers=headers,
            allow_local=allow_local,
            max_bytes=max_bytes,
            prefer_curl=prefer_curl,
            requester=requester,
        )

    ok, reason = is_public_http_url(url, allow_local=allow_local)
    if not ok:
        raise ValueError(f"blocked_url:{reason}")

    path = Path(cache_path) if cache_path else default_http_cache_path()
    now = time.time()
    cached_entry: dict[str, Any] | None = None

    with _CACHE_LOCK:
        entries = _load_cache_locked(path)
        existing = entries.get(url)
        if isinstance(existing, dict) and existing.get("body") is not None:
            cached_entry = dict(existing)
            age = now - float(cached_entry.get("cached_at") or 0.0)
            if ttl_sec > 0 and age < ttl_sec:
                existing["hits"] = int(existing.get("hits") or 0) + 1
                return CachedResponse(
                    status_code=int(cached_entry.get("status_code") or 200),
                    text=str(cached_entry.get("body") or "")[:max_bytes],
                    content_type=str(cached_entry.get("content_type") or ""),
                    url=str(cached_entry.get("final_url") or url),
                    headers={"etag": str(cached_entry.get("etag") or ""), "last-modified": str(cached_entry.get("last_modified") or "")},
                    from_cache=True,
                    not_modified=False,
                )

    hdrs = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    if cached_entry:
        if cached_entry.get("etag"):
            hdrs["If-None-Match"] = str(cached_entry["etag"])
        if cached_entry.get("last_modified"):
            hdrs["If-Modified-Since"] = str(cached_entry["last_modified"])

    resp = _raw_http_get(
        url,
        timeout=timeout,
        headers=hdrs,
        prefer_curl=prefer_curl,
        allow_redirects=True,
        requester=requester,
    )
    if resp.url and resp.url != url and not allow_local:
        ok_dest, reason_dest = is_public_http_url(resp.url, allow_local=False)
        if not ok_dest:
            raise ValueError(f"blocked_redirect_url:{reason_dest}")

    if resp.status_code == 304 and cached_entry and cached_entry.get("body") is not None:
        with _CACHE_LOCK, locked_path(path):
            entries = _load_cache_locked(path)
            cur = dict(entries.get(url) or cached_entry)
            cur["cached_at"] = now
            cur["not_modified_hits"] = int(cur.get("not_modified_hits") or 0) + 1
            if resp.headers.get("etag"):
                cur["etag"] = resp.headers["etag"]
            if resp.headers.get("last-modified"):
                cur["last_modified"] = resp.headers["last-modified"]
            entries[url] = cur
            _save_cache_locked(path, entries)
        return CachedResponse(
            status_code=int(cached_entry.get("status_code") or 200),
            text=str(cached_entry.get("body") or "")[:max_bytes],
            content_type=str(cached_entry.get("content_type") or resp.content_type),
            url=str(cached_entry.get("final_url") or resp.url or url),
            headers=dict(resp.headers),
            from_cache=True,
            not_modified=True,
        )

    if resp.status_code == 200 and len(resp.text.encode("utf-8", errors="ignore")) <= _DEFAULT_MAX_BODY_BYTES:
        etag = resp.headers.get("etag", "")
        last_mod = resp.headers.get("last-modified", "")
        # Persist bodies when conditional validators exist OR for JSON/API feeds within TTL.
        if etag or last_mod or "json" in resp.content_type.lower() or ttl_sec > 0:
            with _CACHE_LOCK, locked_path(path):
                entries = _load_cache_locked(path)
                entries[url] = {
                    "etag": etag,
                    "last_modified": last_mod,
                    "status_code": 200,
                    "content_type": resp.content_type,
                    "final_url": resp.url or url,
                    "cached_at": now,
                    "hits": int((cached_entry or {}).get("hits") or 0),
                    "not_modified_hits": int((cached_entry or {}).get("not_modified_hits") or 0),
                    "body": resp.text,
                }
                _save_cache_locked(path, entries)

    resp.text = resp.text[:max_bytes]
    return resp
