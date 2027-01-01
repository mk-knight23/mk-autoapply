"""Browserless HTML job-listing extraction using Scrapling (+ adaptive relocation).

Scrapling's parser gives CSS/XPath extraction and *adaptive relocation*: an element recorded
on the previous good page can be found again after the site changes tags/classes. MK AutoApply
uses that for **public discovery listing pages only** — never for application forms,
candidate accounts or submission controls (enforced by ``_assert_discovery_only``).

Guardrails:
  * selector profiles are versioned JSON, validated and fingerprinted;
  * every extraction carries a confidence score and a validation result;
  * adaptive matches are accepted only when job identity + required fields validate, and are
    flagged ``needs_review`` + recorded as a layout-change diagnostic;
  * a change never rewrites the stored selectors automatically;
  * no browser is launched (pure HTML parsing; fetching is separate: httpx provider or caller).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from core.discovery.dispatcher import RetryableError
from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
)
from core.discovery.schema import NormalizedJob, normalize_job, utc_now_iso, validate_job

DEFAULT_STORE_PATH = Path(__file__).resolve().parent.parent / "selector_profiles.json"

# Field allowlist — adaptive relocation may only ever target listing fields.
_DISCOVERY_FIELDS = (
    "title", "url", "company", "location", "description", "requisition_id",
    "posted_at", "salary", "employment_type", "skills",
)
_FORBIDDEN_PROFILE_HINTS = ("application", "form", "submit", "login", "auth", "password", "consent")

DEFAULT_PROFILES: dict[str, Any] = {
    "generic_job_cards": {
        "version": "1.0.0",
        "description": "Generic public career-page job card listing.",
        "container": ".job-card, article.opening, li.job, [data-job-id], .job-listing, .opening",
        "fields": {
            "title": ["h2", "h3", "h4", ".job-title", ".title", "a"],
            "url": ["a::attr(href)", "a"],
            "company": [".company", ".employer"],
            "location": [".location", ".job-location", "[data-location]"],
            "description": [".description", ".summary", "p"],
            "requisition_id": ["[data-job-id]::attr(data-job-id)", "[data-requisition]::attr(data-requisition)"],
            "posted_at": ["time::attr(datetime)", ".posted", ".date"],
            "salary": [".salary", ".compensation"],
            "employment_type": [".employment-type", ".job-type"],
            "skills": [".skills", ".tags"],
        },
        "required": ["title", "url"],
    }
}


def _assert_discovery_only(profile_name: str, fields: list[str] | tuple[str, ...]) -> None:
    low = profile_name.lower()
    if any(hint in low for hint in _FORBIDDEN_PROFILE_HINTS):
        raise ValueError(f"selector profile {profile_name!r} looks like an application/login form; "
                         "adaptive relocation is forbidden for sensitive controls")
    for f in fields:
        if f not in _DISCOVERY_FIELDS:
            raise ValueError(f"field {f!r} is not a public discovery listing field")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class SelectorStore:
    """Versioned selector profiles + fingerprints + layout-change diagnostics."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_STORE_PATH
        self.data: dict[str, Any] = {"profiles": {}, "diagnostics": []}
        self._load()

    def _load(self) -> None:
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data["profiles"] = dict(raw.get("profiles") or {})
                    self.data["diagnostics"] = list(raw.get("diagnostics") or [])
            except (OSError, json.JSONDecodeError):
                pass
        for name, profile in DEFAULT_PROFILES.items():
            self.data["profiles"].setdefault(name, json.loads(json.dumps(profile)))

    def profile(self, name: str) -> dict[str, Any]:
        _assert_discovery_only(name, ())
        prof = self.data["profiles"].get(name)
        if prof is None:
            raise KeyError(f"unknown selector profile: {name}")
        _assert_discovery_only(name, [f for f in (prof.get("fields") or {})])
        return prof

    def fingerprint(self, profile_name: str) -> dict[str, Any] | None:
        return (self.data["profiles"].get(profile_name) or {}).get("fingerprint")

    def record_success(self, profile_name: str, *, fingerprint: dict[str, Any] | None = None,
                       confidence: float = 0.0, count: int = 0) -> None:
        prof = self.profile(profile_name)
        prof["last_success_at"] = _now()
        prof["last_confidence"] = round(float(confidence), 3)
        prof["last_count"] = int(count)
        if fingerprint:
            prof["fingerprint"] = fingerprint

    def record_failure(self, profile_name: str, *, reason: str, adaptive_used: bool,
                       recovered: int = 0, detail: str = "") -> None:
        prof = self.profile(profile_name)
        prof["failures"] = int(prof.get("failures", 0)) + 1
        prof["last_failure_at"] = _now()
        entry = {
            "at": _now(),
            "profile": profile_name,
            "reason": reason,
            "adaptive_used": bool(adaptive_used),
            "recovered": int(recovered),
            "detail": detail[:300],
        }
        diags = self.data.setdefault("diagnostics", [])
        diags.append(entry)
        del diags[:-200]

    def bump_version(self, profile_name: str, *, fields: dict[str, Any] | None = None,
                     container: str | None = None) -> str:
        """Explicit selector revision (never done automatically on adaptive recovery)."""
        prof = self.profile(profile_name)
        if fields:
            _assert_discovery_only(profile_name, list(fields))
            prof.setdefault("fields", {}).update(fields)
        if container:
            prof["container"] = container
        major, minor, patch = (prof.get("version") or "1.0.0").split(".")[:3]
        prof["version"] = f"{major}.{minor}.{int(patch) + 1}"
        prof["updated_at"] = _now()
        return prof["version"]

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        return self.path


def _text_of(node: Any) -> str:
    try:
        if node is None:
            return ""
        txt = getattr(node, "text", None)
        if isinstance(txt, str):
            return " ".join(txt.split()).strip()
        if hasattr(node, "css"):
            parts = [p.strip() for p in node.css("::text").getall() if p and p.strip()]
            return " ".join(" ".join(parts).split()).strip()
        return str(node).strip()
    except Exception:
        return ""


def _attr_of(node: Any, attr: str) -> str:
    try:
        attrib = getattr(node, "attrib", None)
        if attrib is not None:
            return str(attrib.get(attr) or "").strip()
    except Exception:
        pass
    return ""


def _extract_json_ld(selector: Any, base_url: str, provider: str) -> list[NormalizedJob]:
    """Read schema.org JobPosting JSON-LD blocks (highest-confidence structured source)."""
    out: list[NormalizedJob] = []
    canonical_hint = ""
    try:
        canonical_hint = str(selector.css('link[rel="canonical"]::attr(href)').get() or "").strip()
        if not canonical_hint:
            canonical_hint = str(selector.css('meta[property="og:url"]::attr(content)').get() or "").strip()
    except Exception:
        canonical_hint = ""
    try:
        blocks = selector.css('script[type="application/ld+json"]::text').getall()
    except Exception:
        blocks = []
    today_iso = time.strftime("%Y-%m-%d", time.gmtime())
    for raw in blocks or []:
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("@graph"):
                items.extend(x for x in item["@graph"] if isinstance(x, dict))
                continue
            kind = str(item.get("@type") or "")
            if "JobPosting" not in kind:
                continue
            org = item.get("hiringOrganization") or {}
            loc_raw = item.get("jobLocation") or {}
            locs = loc_raw if isinstance(loc_raw, list) else [loc_raw]
            loc_parts: list[str] = []
            for loc in locs:
                if not isinstance(loc, dict):
                    continue
                address = loc.get("address") or {}
                if isinstance(address, dict):
                    part = ", ".join(
                        str(v) for v in (
                            address.get("addressLocality"),
                            address.get("addressRegion"),
                            address.get("addressCountry"),
                        ) if v
                    )
                else:
                    part = str(address or "")
                if part and part not in loc_parts:
                    loc_parts.append(part)
            location = "; ".join(loc_parts)
            salary = ""
            base_salary = item.get("baseSalary") or {}
            if isinstance(base_salary, dict):
                value = base_salary.get("value") or {}
                if isinstance(value, dict) and value.get("value"):
                    salary = f"{value.get('value')} {base_salary.get('currency') or value.get('unitText') or ''}".strip()
                elif base_salary.get("value"):
                    salary = str(base_salary.get("value"))
            ident = item.get("identifier")
            ident_url = ident if isinstance(ident, str) and ident.startswith(("http://", "https://", "/")) else ""
            raw_same = item.get("sameAs")
            same_as = raw_same[0] if isinstance(raw_same, list) and raw_same else (raw_same if isinstance(raw_same, str) else "")
            job_url = str(item.get("url") or same_as or ident_url or canonical_hint or base_url or "").strip()
            valid_through = str(item.get("validThrough") or "").strip()
            is_expired = bool(valid_through and len(valid_through) >= 10 and valid_through[:10] < today_iso)
            req_id = str(ident.get("value") if isinstance(ident, dict) else (ident or "")).strip()
            job = normalize_job(
                {
                    "title": item.get("title") or "",
                    "url": job_url,
                    "company": org.get("name") if isinstance(org, dict) else str(org or ""),
                    "location": location,
                    "description": item.get("description") or "",
                    "employment_type": item.get("employmentType") or "",
                    "posted_at": item.get("datePosted") or "",
                    "salary": salary,
                    "requisition_id": req_id,
                    "expired": is_expired,
                    "remote_eligible": bool(item.get("jobLocationType") == "TELECOMMUTE"),
                },
                provider=provider,
                source_platform="json_ld",
                confidence=1.0,
                base_url=base_url,
            )
            if validate_job(job)[0]:
                out.append(job)
    return out


class ScraplingProvider(DiscoveryProvider):
    capabilities = ProviderCapabilities(
        name="scrapling",
        version="1.0.0",
        kind="html",
        requires_browser=False,
        requires_auth=False,
        network=False,  # parsing only; the caller supplies HTML
        supports_adaptive_extraction=True,
        enabled_by_default=True,
        description="Browserless HTML listing extraction (Scrapling parser + adaptive relocation).",
    )

    def __init__(self, *, store: SelectorStore | str | Path | None = None, min_confidence: float = 0.5):
        self.store = store if isinstance(store, SelectorStore) else SelectorStore(store)
        self.min_confidence = float(min_confidence)

    def available(self) -> tuple[bool, str]:
        try:
            import scrapling.parser  # noqa: F401
        except Exception as exc:  # pragma: no cover - optional dependency
            return False, f"scrapling_unavailable: {exc}"
        return True, "ready"

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        started = time.time()
        result = self._result(request, provider=self.capabilities.name, started=started)
        html = str(request.extra.get("html") or "")
        if not html:
            result.errors.append("missing_html")
            return result
        profile_name = request.profile or "generic_job_cards"
        try:
            prof = self.store.profile(profile_name)
        except (KeyError, ValueError) as exc:
            result.errors.append(str(exc))
            return result
        ok, reason = self.available()
        if not ok:
            raise RetryableError(reason, retryable=False)
        from scrapling.parser import Selector

        page = Selector(html)
        base_url = request.base_url or request.url
        stats: dict[str, Any] = {"profile": profile_name, "profile_version": prof.get("version")}
        jobs: list[NormalizedJob] = []

        # 1) structured JSON-LD (no heuristics needed)
        json_ld_jobs = _extract_json_ld(page, base_url, self.capabilities.name)
        if json_ld_jobs:
            stats["json_ld"] = len(json_ld_jobs)
            jobs.extend(json_ld_jobs)

        # 2) selector-profile extraction
        containers = []
        container_sel = prof.get("container") or ""
        if container_sel:
            try:
                containers = list(page.css(container_sel))
            except Exception as exc:
                stats["container_error"] = str(exc)[:200]
        stats["containers"] = len(containers)

        extractor = _CardExtractor(prof=prof, base_url=base_url, provider=self.capabilities.name)
        card_jobs: list[NormalizedJob] = []
        rejected: list[str] = []
        for node in containers:
            job, why = extractor.extract(node)
            if job is None:
                rejected.append(why)
                continue
            card_jobs.append(job)
        stats["card_jobs"] = len(card_jobs)
        stats["rejected"] = len(rejected)
        jobs.extend(card_jobs)

        if card_jobs:
            best = max(j.extraction_confidence for j in card_jobs)
            fingerprint = extractor.fingerprint(page, containers[0])
            self.store.record_success(profile_name, fingerprint=fingerprint, confidence=best, count=len(card_jobs))
            stats["confidence"] = best
        elif not json_ld_jobs:
            # 3) adaptive relocation (Scrapling relocate) — validated, never auto-adopted
            recovered = self._adaptive_recover(page, prof, base_url, request)
            stats["adaptive_recovered"] = len(recovered)
            if recovered:
                jobs.extend(recovered)
                self.store.record_failure(profile_name, reason="container_selector_missed",
                                          adaptive_used=True, recovered=len(recovered))
                stats["needs_review"] = True
            else:
                self.store.record_failure(profile_name, reason="container_selector_missed",
                                          adaptive_used=True, recovered=0)
                result.errors.append("extraction_failed_after_adaptive")
                raise RetryableError("listing extraction failed (selector + adaptive)", retryable=False)

        seen: set[str] = set()
        seen_signatures: set[tuple[str, str]] = set()
        for job in jobs:
            sig = (job.title.strip().lower(), job.company.strip().lower())
            if job.job_key in seen or (sig[0] and sig[1] and sig in seen_signatures):
                continue
            seen.add(job.job_key)
            if sig[0] and sig[1]:
                seen_signatures.add(sig)
            if request.max_items and len(result.jobs) >= request.max_items:
                break
            result.jobs.append(job)
        stats["jobs"] = len(result.jobs)
        result.stats = stats
        result.elapsed_sec = time.time() - started
        return result

    def _adaptive_recover(self, page: Any, prof: dict[str, Any], base_url: str, request: DiscoveryRequest) -> list[NormalizedJob]:
        """Recover listing cards after a layout change (Scrapling relocate + validated fallback).

        Scrapling's ``relocate`` is tried first at decreasing similarity thresholds; when the
        page changed too much (reported upstream limitation: changed tag types / removed
        siblings) a deterministic heading+link heuristic proposes candidates. Every adaptive
        candidate is validated (title + public URL on the same host), flagged
        ``needs_review`` and never auto-adopted into the stored selectors.
        """
        profile_name = request.profile or "generic_job_cards"
        fp = self.store.fingerprint(profile_name) or {}
        snippet = str(fp.get("container_snippet") or fp.get("title_snippet") or "")
        title_tag = str(fp.get("title_tag") or "").strip()
        candidates: list[tuple[Any, Any]] = []  # (container, title_node)
        if snippet:
            try:
                from scrapling.parser import Selector

                old_page = Selector(snippet)
                old_el = old_page.css(title_tag).first if title_tag else None
                if old_el is not None:
                    for pct in (40, 25, 15):
                        relocated = page.relocate(old_el, percentage=pct) or []
                        if relocated:
                            for el in relocated:
                                parent = None
                                try:
                                    parent = el.getparent() if hasattr(el, "getparent") else getattr(el, "parent", None)
                                except Exception:
                                    parent = None
                                candidates.append((parent if parent is not None else el, el))
                            break
            except Exception:
                candidates = []
        if not candidates:
            candidates = _heading_link_candidates(page)
        else:
            candidates.extend(_heading_link_candidates(page))
        out: list[NormalizedJob] = []
        seen_urls: set[str] = set()
        for container, title_node in candidates[:200]:
            job = self._extract_adaptive_job(container, title_node, base_url)
            if job is None:
                continue
            ok, _missing = validate_job(job)
            if not ok or job.apply_url in seen_urls:
                continue
            host_ok = True
            if base_url:
                try:
                    host_ok = urlparse(job.apply_url).hostname == urlparse(base_url).hostname
                except ValueError:
                    host_ok = False
            if not host_ok or not (2 <= len(job.title) <= 160):
                continue
            seen_urls.add(job.apply_url)
            job.raw_meta = {**job.raw_meta, "adaptive": True, "needs_review": True}
            out.append(job)
        return out

    def _extract_adaptive_job(self, container: Any, title_node: Any, base_url: str) -> NormalizedJob | None:
        title = _any_text(title_node)
        if not title:
            return None
        href = _any_href(container) or _any_href(title_node)
        if not href:
            return None
        if base_url:
            href = urljoin(base_url, href)
        job = normalize_job(
            {"title": title, "url": href},
            provider=self.capabilities.name,
            source_platform="html_listing_adaptive",
            confidence=0.35,
            base_url=base_url,
        )
        return job


def _any_text(node: Any) -> str:
    if node is None:
        return ""
    if hasattr(node, "text_content"):
        try:
            return " ".join(str(node.text_content() or "").split()).strip()
        except Exception:
            pass
    if hasattr(node, "css"):
        return _text_of(node)
    return str(node or "").strip()


def _any_href(node: Any) -> str:
    if node is None:
        return ""
    try:
        if hasattr(node, "xpath"):
            hrefs = node.xpath(".//a/@href") or []
            if hrefs:
                return str(hrefs[0]).strip()
        if hasattr(node, "css"):
            val = node.css("a::attr(href)").get()
            if val:
                return str(val).strip()
        attrib = getattr(node, "attrib", None)
        if attrib and attrib.get("href"):
            return str(attrib.get("href")).strip()
        if hasattr(node, "findall"):
            for a in node.findall(".//a"):
                href = getattr(a, "attrib", {}).get("href")
                if href:
                    return str(href).strip()
    except Exception:
        return ""
    return ""


def _heading_link_candidates(page: Any) -> list[tuple[Any, Any]]:
    """Deterministic fallback: heading nodes whose card ancestor contains a link."""
    out: list[tuple[Any, Any]] = []
    try:
        headings = list(page.css("h2, h3, h4, [role=\"heading\"]"))
    except Exception:
        return out
    for h in headings:
        try:
            container = getattr(h, "parent", None)
            if container is None or not hasattr(container, "css"):
                continue
            ancestors_ok = True
            try:
                for anc in h.iterancestors():
                    tag = str(getattr(anc, "tag", "") or "").lower()
                    if tag in {"nav", "header", "footer"}:
                        ancestors_ok = False
                        break
                    if tag in {"body", "html"}:
                        break
            except Exception:
                pass
            if not ancestors_ok:
                continue
            if _any_href(container):
                out.append((container, h))
        except Exception:
            continue
    return out


def _try_selectors(container: Any, selectors: list[str], attr: str | None = None) -> str:
    for sel in selectors or []:
        try:
            if "::" in sel:
                val = container.css(sel).get()
            else:
                val = container.css(f"{sel}::text").get()
            if val and str(val).strip():
                return str(val).strip()
        except Exception:
            continue
    return ""


def _try_url(container: Any, selectors: list[str], base_url: str) -> str:
    for sel in selectors or []:
        try:
            if "::attr(" in sel:
                val = container.css(sel).get()
                if val:
                    return urljoin(base_url, str(val).strip()) if base_url else str(val).strip()
                continue
            node = container.css(sel).first
            href = ""
            if node is not None:
                href = str(getattr(node, "attrib", {}).get("href") or "").strip()
            if href:
                return urljoin(base_url, href) if base_url else href
        except Exception:
            continue
    return ""


class _CardExtractor:
    def __init__(self, *, prof: dict[str, Any], base_url: str, provider: str):
        self.prof = prof
        self.base_url = base_url
        self.provider = provider
        self.fields: dict[str, list[str]] = prof.get("fields") or {}
        _assert_discovery_only(str(prof.get("name") or "generic"), list(self.fields))

    def extract(self, node: Any) -> tuple[NormalizedJob | None, str]:
        raw: dict[str, Any] = {}
        title = _try_selectors(node, self.fields.get("title") or [])
        raw["title"] = title
        raw["url"] = _try_url(node, self.fields.get("url") or [], self.base_url)
        present = 0
        for field in ("company", "location", "description", "requisition_id", "posted_at",
                      "salary", "employment_type", "skills"):
            value = _try_selectors(node, self.fields.get(field) or [])
            if value:
                present += 1
                raw[field] = value
        if not raw["title"] or not raw["url"]:
            return None, "missing_title_or_url"
        confidence = round(min(1.0, 0.4 + 0.08 * present), 3)
        job = normalize_job(
            raw,
            provider=self.provider,
            source_platform="html_listing",
            confidence=confidence,
            selector_version=str(self.prof.get("version") or ""),
            base_url=self.base_url,
        )
        ok, _missing = validate_job(job)
        if not ok:
            return None, "validation_failed"
        if confidence < 0.5:
            return None, "low_confidence"
        return job, ""

    def fingerprint(self, page: Any, first_container: Any) -> dict[str, Any]:
        fp: dict[str, Any] = {"captured_at": utc_now_iso(), "profile_version": self.prof.get("version")}
        try:
            title_node = first_container.css((self.fields.get("title") or ["h2"])[0]).first
            if title_node is not None:
                fp["title_tag"] = getattr(title_node, "tag", "") or ""
                fp["title_snippet"] = str(title_node)[:2000]
        except Exception:
            pass
        try:
            fp["container_tag"] = getattr(first_container, "tag", "") or ""
            fp["container_snippet"] = str(first_container)[:4000]
        except Exception:
            pass
        return fp
