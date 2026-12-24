"""Browser-backed fallback for public discovery (P0 activation of lightweight engines).

The daily discovery pipeline is API-first. When an official ATS board returns no jobs
(JS-rendered board page, API hiccup) or a configured public career page is JavaScript
rendered, this module asks ``DiscoveryManager`` for an ``html_listing`` request: static
HTML extraction (Scrapling) first, then — only when that yields nothing — the qualified
lightweight browser provider (Lightpanda / Obscura / Moli). A full browser is never
launched here and Google Chrome is never touched.

Safety:
  * only public http(s) URLs (SSRF guard in the providers; ``allow_local`` for fixtures);
  * skipped entirely when the operating mode forbids the lightweight family
    (``chrome_only`` / ``chromium_free``) or the resource governor refuses admission;
  * bounded: at most ``max_boards`` fallback requests per pass, one retry-free attempt each;
  * the engine process is shut down by the provider after every request.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from core.automation.browser_config import LIGHTWEIGHT, load_browser_config, mode_allows_family

BOARD_PUBLIC_URLS: dict[str, str] = {
    "greenhouse": "https://boards.greenhouse.io/{slug}",
    "lever": "https://jobs.lever.co/{slug}",
    "ashby": "https://jobs.ashbyhq.com/{slug}",
}

DEFAULT_MAX_FALLBACK_BOARDS = 8


def public_board_url(ats: str, slug: str) -> str:
    template = BOARD_PUBLIC_URLS.get(str(ats or "").strip().lower())
    if not template or not slug:
        return ""
    return template.format(slug=str(slug).strip())


def empty_boards(result: Any, stats: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Boards whose official-API fetch produced zero jobs (or failed)."""
    st = stats if stats is not None else (getattr(result, "stats", {}) or {})
    rows = st.get("empty_boards")
    if isinstance(rows, list):
        return [b for b in rows if isinstance(b, dict) and b.get("slug")]
    return []


def career_pages_from_config(config_path: str | Path) -> list[dict[str, str]]:
    """Public JS career-page URLs configured under ``ats_boards.career_pages``."""
    path = Path(config_path)
    if not path.is_file():
        return []
    try:
        import yaml

        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return []
    ats_cfg = cfg.get("ats_boards") or {}
    pages = ats_cfg.get("career_pages") or []
    out: list[dict[str, str]] = []
    if not isinstance(pages, list):
        return out
    for raw in pages:
        if isinstance(raw, dict):
            url = str(raw.get("url") or "").strip()
            company = str(raw.get("company") or "").strip()
        else:
            url = str(raw or "").strip()
            company = ""
        if url.startswith(("http://", "https://")):
            out.append({"url": url, "company": company})
    return out


def _static_fetch(url: str, *, timeout: float = 10.0) -> str:
    """Plain HTTP GET for the static-HTML extraction step (never executes JavaScript).

    Returns the HTML body or "" on any failure. Deliberately bounded and unauthenticated:
    this only fetches a public page so the browserless extractor gets a chance before a
    lightweight browser is launched.
    """
    try:
        import httpx

        with httpx.Client(follow_redirects=True, timeout=timeout,
                          headers={"User-Agent": "Mozilla/5.0 (compatible; MK-AutoApply/1.0)"}) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return ""
        ctype = str(resp.headers.get("content-type") or "").lower()
        if "html" not in ctype and "xml" not in ctype:
            return ""
        return resp.text[:2_000_000]
    except Exception:  # noqa: BLE001 - static fetch is best-effort
        return ""


def browser_fallback_allowed(root: str | Path | None = None, *, config: dict[str, Any] | None = None) -> tuple[bool, str]:
    cfg = config if config is not None else load_browser_config(root)
    ok, why = mode_allows_family(LIGHTWEIGHT, cfg)
    if not ok:
        return False, f"mode_blocks_lightweight:{why}"
    return True, "allowed"


def run_browser_fallback(
    manager: Any,
    *,
    boards: list[dict[str, Any]],
    career_pages: list[dict[str, Any]] | None = None,
    max_boards: int = DEFAULT_MAX_FALLBACK_BOARDS,
    allow_local: bool = False,
    all_titles: bool = True,
    root: str | Path | None = None,
    config: dict[str, Any] | None = None,
    static_fetcher: Any = None,
) -> dict[str, Any]:
    """Run html_listing requests (static → lightweight browser) for boards/career pages.

    Returns a report dict with per-request decisions and the collected jobs (not yet ingested).
    Never raises: each request failure is recorded.
    """
    from core.discovery.providers.base import DiscoveryRequest

    started = time.time()
    report: dict[str, Any] = {
        "enabled": True,
        "requests": [],
        "jobs": [],
        "errors": [],
        "requests_attempted": 0,
        "jobs_found": 0,
        "engines_used": [],
    }
    allowed, why = browser_fallback_allowed(root, config=config)
    if not allowed:
        report["enabled"] = False
        report["skipped"] = why
        return report

    targets: list[dict[str, Any]] = []
    for board in boards or []:
        url = public_board_url(str(board.get("ats") or ""), str(board.get("slug") or ""))
        if not url:
            continue
        targets.append({
            "url": url,
            "company": str(board.get("slug") or "").title(),
            "ats": str(board.get("ats") or ""),
            "source": "empty_ats_board",
            "api_error": bool(board.get("_api_error")),
        })
    for page in career_pages or []:
        url = str(page.get("url") or "").strip()
        if not url:
            continue
        targets.append({
            "url": url,
            "company": str(page.get("company") or ""),
            "ats": "career_page",
            "source": "configured_career_page",
            "api_error": False,
        })
    targets = targets[: max(0, int(max_boards))]
    report["targets"] = len(targets)

    for target in targets:
        url = target["url"]
        extra: dict[str, Any] = {
            "js_fallback": True,
            "company": target.get("company") or "",
            "all_titles": bool(all_titles),
            "capability_required": "js_rendering",
        }
        fetcher = static_fetcher if static_fetcher is not None else _static_fetch
        try:
            static_html = fetcher(url) or ""
        except Exception:  # noqa: BLE001
            static_html = ""
        if static_html:
            extra["html"] = static_html
        request = DiscoveryRequest(
            kind="html_listing",
            url=url,
            title_keywords=[] if all_titles else None,
            max_items=500 if all_titles else 200,
            allow_local=bool(allow_local),
            extra=extra,
        )
        report["requests_attempted"] += 1
        try:
            result, record = manager.discover(request)
        except Exception as exc:  # noqa: BLE001 - fallback must never crash discovery
            err = f"{type(exc).__name__}: {str(exc)[:200]}"
            report["errors"].append({"url": url, "error": err})
            report["requests"].append({"url": url, "provider": "", "jobs": 0, "errors": [err]})
            continue
        jobs = list(getattr(result, "jobs", []) or [])
        provider = str(getattr(result, "provider", "") or record.get("provider") or "")
        for job in jobs:
            try:
                job.source_platform = job.source_platform or provider
            except Exception:
                pass
        report["jobs"].extend(jobs)
        report["jobs_found"] += len(jobs)
        if provider and provider not in report["engines_used"]:
            report["engines_used"].append(provider)
        engine = str((getattr(result, "stats", {}) or {}).get("engine") or "")
        report["requests"].append({
            "url": url,
            "source": target["source"],
            "provider": provider,
            "engine": engine,
            "jobs": len(jobs),
            "errors": list(getattr(result, "errors", []) or [])[:3],
            "fallback_from": record.get("fallback_from", ""),
            "fallback_reason": record.get("fallback_reason", ""),
            "elapsed_sec": record.get("elapsed_sec", 0.0),
            "selection": record.get("selection", ""),
        })
    report["elapsed_sec"] = round(time.time() - started, 3)
    return report
