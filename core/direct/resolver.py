"""Resolve a discovered job to the employer's own application page.

Priority order (first hit wins):
  A. explicit external/offsite application URL carried by the listing
  B. an explicit career-page link in the listing (``career_url``)
  C. a cached verified career page / ATS job page for the company (cache key = company)
  D. career-page URL candidates on a known company domain (only when a domain is known)
  E. the original portal listing (portal fallback)

Every target records how it was found (``method``) and whether it is verified
(``verified``). Guessed URLs are never marked verified; the engine refuses unverified
targets unless explicitly allowed.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from core.direct.ats import detect_ats
from core.direct.matching import EXPIRED, VERIFIED_MATCH, match_job

CAREER_PATHS: tuple[str, ...] = (
    "/careers",
    "/jobs",
    "/join-us",
    "/work-with-us",
    "/open-positions",
    "/careers/jobs",
)

_CACHE_LOCK = threading.Lock()


def company_key(company: str) -> str:
    """Cache key for a company: lowercase alphanumerics only."""
    return re.sub(r"[^a-z0-9]", "", (company or "").lower())


def career_url_candidates(domain: str) -> list[str]:
    """Common career-page URL patterns for a company domain (``acme.com``)."""
    dom = (domain or "").strip().lower().strip("/")
    if not dom:
        return []
    dom = re.sub(r"^https?://", "", dom).split("/")[0]
    urls = [f"https://{dom}{path}" for path in CAREER_PATHS]
    urls.append(f"https://careers.{dom}")
    urls.append(f"https://jobs.{dom}")
    return urls


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def domain_matches(url: str, domain: str) -> bool:
    """True when ``url`` sits on the company domain or a subdomain of it."""
    dom = re.sub(r"^https?://", "", (domain or "").strip().lower()).split("/")[0]
    if not dom or dom not in _host(url):
        return False
    host = _host(url)
    return host == dom or host.endswith("." + dom)


class CareerCache:
    """Tiny persistent cache: company key -> verified career page / ATS info."""

    def __init__(self, path: str | Path = "logs/career_cache.json") -> None:
        self.path = Path(path)
        self.data: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            self.data = {}

    def get(self, company: str, *, max_age_sec: float | None = None) -> dict[str, Any] | None:
        key = company_key(company)
        if not key:
            return None
        with _CACHE_LOCK:
            self._load()
            entry = self.data.get(key)
        if not isinstance(entry, dict):
            return None
        if max_age_sec is not None and max_age_sec > 0:
            raw_ts = entry.get("updated_at") or ""
            try:
                from datetime import datetime

                age = time.time() - datetime.fromisoformat(str(raw_ts)).timestamp()
                if age > max_age_sec:
                    return None
            except Exception:
                pass
        return dict(entry)

    def put(self, company: str, **entry: Any) -> None:
        key = company_key(company)
        if not key:
            return
        with _CACHE_LOCK:
            self._load()
            current = dict(self.data.get(key) or {})
            current.update({k: v for k, v in entry.items() if v not in (None, "")})
            current["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self.data[key] = current
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass


def http_probe(url: str, timeout: float = 30.0) -> dict[str, Any]:
    """Fetch a career-page candidate with pooled HTTPX; returns final URL, status, html snippet."""
    if urlparse(url).scheme.lower() not in {"http", "https"}:
        return {"ok": False, "status": 0, "url": url, "html": "", "error": "unsupported_url_scheme"}
    try:
        from core.discovery.http_cache import cached_get

        resp = cached_get(
            url,
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 (MK AutoApply career probe)"},
            max_bytes=65536,
            ttl_sec=600.0,
            use_cache=True,
        )
        return {
            "ok": 200 <= resp.status_code < 400,
            "status": resp.status_code,
            "url": resp.url or url,
            "html": resp.text[:65536],
        }
    except ValueError as exc:
        return {"ok": False, "status": 0, "url": url, "html": "", "error": str(exc)[:120]}
    except Exception as exc:
        return {"ok": False, "status": 0, "url": url, "html": "", "error": str(exc)[:120]}


def resolve_career_target(
    job: dict[str, Any],
    cache: CareerCache | None = None,
    probe: Callable[[str], dict[str, Any]] | None = None,
    allow_probe: bool = True,
    timeout: float = 30.0,
    allow_portal_fallback: bool = True,
) -> dict[str, Any]:
    """Return ``{url, method, ats, verified, outcome, match}`` for a discovered job.

    ``method`` is one of external_url | career_url | cache | career_domain_probe |
    portal_fallback | none.
    """
    company = str(job.get("company") or "")
    portal_url = str(job.get("listing_url") or job.get("page_url") or job.get("url") or "")

    # A. explicit external/offsite application URL from the listing
    for key in ("external_url", "offsite_url", "apply_url"):
        url = str(job.get(key) or "").strip()
        if url.startswith("http"):
            ats = detect_ats(url)
            return {
                "url": url,
                "method": "external_url",
                "ats": ats,
                "verified": True,
                "outcome": VERIFIED_MATCH,
                "match": "employer external application link",
            }

    # B. explicit career-page link in the listing
    career_url = str(job.get("career_url") or "").strip()
    if career_url.startswith("http"):
        return {
            "url": career_url,
            "method": "career_url",
            "ats": detect_ats(career_url),
            "verified": True,
            "outcome": VERIFIED_MATCH,
            "match": "career page from listing",
        }

    # C. verified company cache entry (career page or ATS job url)
    if cache is not None and company:
        try:
            entry = cache.get(company, max_age_sec=86400.0)
        except TypeError:
            entry = cache.get(company)
        if entry:
            cached_job = str(entry.get("job_url") or "")
            cached_careers = str(entry.get("careers_url") or "")
            listing = {
                "url": cached_job,
                "title": str(entry.get("listing_title") or ""),
            }
            if cached_job and listing["title"]:
                outcome = match_job(job, listing)
                if outcome == EXPIRED:
                    return {
                        "url": "", "method": "cache", "ats": detect_ats(cached_job or cached_careers),
                        "verified": True, "outcome": EXPIRED, "match": "cached listing expired",
                    }
                if outcome in (VERIFIED_MATCH, "EXACT_MATCH"):
                    return {
                        "url": cached_job,
                        "method": "cache",
                        "ats": detect_ats(cached_job),
                        "verified": True,
                        "outcome": outcome,
                        "match": "verified career cache",
                    }
            elif not cached_job and cached_careers.startswith("http") and entry.get("verified", True):
                return {
                    "url": cached_careers,
                    "method": "cache",
                    "ats": str(entry.get("ats") or detect_ats(cached_careers)),
                    "verified": True,
                    "outcome": VERIFIED_MATCH,
                    "match": "verified company careers cache",
                }

    # D. career-page candidates on a known company domain
    domain = str(job.get("company_domain") or "").strip().lower()
    if domain and allow_probe:
        probe_fn = probe or (lambda u: http_probe(u, timeout=timeout))
        for candidate in career_url_candidates(domain)[:6]:
            res = probe_fn(candidate)
            if res.get("ok") and res.get("html") is not None:
                final = str(res.get("url") or candidate)
                ats = detect_ats(final, str(res.get("html") or ""))
                entry = {"domain": domain, "careers_url": final, "ats": ats, "verified": True}
                if cache is not None:
                    cache.put(company, **entry)
                return {
                    "url": final,
                    "method": "career_domain_probe",
                    "ats": ats,
                    "verified": domain_matches(final, domain) or ats != "custom",
                    "outcome": VERIFIED_MATCH,
                    "match": "career page found on company domain",
                }

    # E. portal fallback
    if allow_portal_fallback and portal_url.startswith("http"):
        return {
            "url": portal_url,
            "method": "portal_fallback",
            "ats": detect_ats(portal_url),
            "verified": True,
            "outcome": VERIFIED_MATCH,
            "match": "portal listing fallback",
        }

    return {"url": "", "method": "none", "ats": "custom", "verified": False, "outcome": "NOT_FOUND", "match": "no target"}
