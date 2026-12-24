"""Public ATS JSON feed provider (Greenhouse / Lever / Ashby boards).

Reuses the verified public board endpoints already used by
``scripts/scrape/scrape_ats_boards.py`` but returns canonical ``NormalizedJob`` rows and runs
through the adaptive dispatcher. No browser, no authentication, no credentials.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from core.discovery.dispatcher import AdaptiveDispatcher, RateLimitError, RetryableError
from core.discovery.providers.base import (
    DiscoveryProvider,
    DiscoveryRequest,
    DiscoveryResult,
    ProviderCapabilities,
)
from core.discovery.schema import NormalizedJob, normalize_job, utc_now_iso

_BOARD_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
}


def _default_board_fetcher(ats: str, slug: str, title_keywords: list[str] | None) -> list[dict[str, Any]]:
    from scripts.scrape import scrape_ats_boards as sab

    fetchers = {
        "greenhouse": sab.fetch_greenhouse_board,
        "lever": sab.fetch_lever_board,
        "ashby": sab.fetch_ashby_board,
    }
    if ats not in fetchers:
        raise ValueError(f"unsupported ats family: {ats}")
    return fetchers[ats](slug, title_keywords=title_keywords)


def _unfiltered_board_rows(ats: str, slug: str) -> list[dict[str, Any]]:
    """Fetch every public posting on a board (no title keyword filter) for the shared catalog.

    Candidate-specific role filtering happens later, deterministically, at distribution time
    (``core.candidates.discovery_store.matches_candidate_preferences``), so one shared crawl
    can serve every candidate's role family.
    """
    from scripts.scrape import scrape_ats_boards as sab

    rows: list[dict[str, Any]] = []
    if ats == "greenhouse":
        resp = sab._board_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        if getattr(resp, "status_code", 0) != 200:
            return []
        for job in (resp.json() or {}).get("jobs") or []:
            title = str(job.get("title") or "").strip()
            url = str(job.get("absolute_url") or "").strip()
            if not title or not url:
                continue
            rows.append({"ats": "greenhouse", "source": f"boards_api:{slug}", "title": title,
                         "company": slug.title(), "url": url,
                         "posted_at": str(job.get("first_published") or job.get("updated_at") or ""),
                         "requisition_id": str(job.get("id") or ""),
                         "location": str(((job.get("location") or {}) or {}).get("name") or "")})
    elif ats == "lever":
        resp = sab._board_get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
        if getattr(resp, "status_code", 0) != 200:
            return []
        jobs = resp.json() or []
        for job in jobs if isinstance(jobs, list) else []:
            title = str(job.get("text") or "").strip()
            url = str(job.get("applyUrl") or job.get("hostedUrl") or "").strip()
            if not title or not url:
                continue
            rows.append({"ats": "lever", "source": f"lever_api:{slug}", "title": title,
                         "company": slug.title(), "url": url,
                         "posted_at": sab._iso_from_ms(job.get("createdAt")),
                         "requisition_id": str(job.get("id") or ""),
                         "location": str(((job.get("categories") or {}) or {}).get("location") or ""),
                         "employment_type": str(((job.get("categories") or {}) or {}).get("commitment") or "")})
    elif ats == "ashby":
        resp = sab._board_get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        if getattr(resp, "status_code", 0) != 200:
            return []
        for job in (resp.json() or {}).get("jobs") or []:
            title = str(job.get("title") or "").strip()
            url = str(job.get("applicationUrl") or job.get("jobUrl") or "").strip()
            if not title or not url:
                continue
            rows.append({"ats": "ashby", "source": f"ashby_api:{slug}", "title": title,
                         "company": slug.title(), "url": url,
                         "posted_at": str(job.get("publishedAt") or job.get("updatedAt") or ""),
                         "requisition_id": str(job.get("id") or ""),
                         "location": str(job.get("location") or ""),
                         "employment_type": str(job.get("employmentType") or ""),
                         "remote": bool(job.get("isRemote"))})
    else:
        raise ValueError(f"unsupported ats family: {ats}")
    return rows


class OfficialAtsProvider(DiscoveryProvider):
    capabilities = ProviderCapabilities(
        name="official_ats",
        version="1.0.0",
        kind="official_api",
        requires_browser=False,
        requires_auth=False,
        network=True,
        enabled_by_default=True,
        description="Public Greenhouse/Lever/Ashby board JSON feeds (no browser, no login).",
    )

    def __init__(
        self,
        *,
        fetcher: Callable[[str, str, list[str] | None], list[dict[str, Any]]] | None = None,
        admission: Callable[[], bool] | None = None,
    ):
        self._fetcher = fetcher or _default_board_fetcher
        self.admission = admission

    def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        started = time.time()
        result = self._result(request, provider=self.capabilities.name, started=started)
        boards = list(request.boards or [])
        if not boards:
            result.errors.append("no_boards_requested")
            return result
        stats: dict[str, Any] = {"boards": len(boards), "fetched": 0, "jobs": 0, "errors": 0}
        keyword_terms = request.title_keywords
        all_titles = bool(request.extra.get("all_titles"))

        def worker(board: dict[str, str]) -> list[NormalizedJob]:
            ats = str(board.get("ats") or "").strip().lower()
            slug = str(board.get("slug") or "").strip()
            if ats not in _BOARD_URLS or not slug:
                raise ValueError(f"invalid board spec: {board!r}")
            if all_titles and self._fetcher is _default_board_fetcher:
                rows = _unfiltered_board_rows(ats, slug)
            else:
                rows = self._fetcher(ats, slug, None if all_titles else keyword_terms)
            out: list[NormalizedJob] = []
            for row in rows or []:
                r = dict(row)
                r.setdefault("ats_provider", ats)
                r.setdefault("company", slug.title())
                r.setdefault("source", f"boards_api:{slug}")
                r.setdefault("discovered_at", utc_now_iso())
                job = normalize_job(
                    r,
                    provider=self.capabilities.name,
                    source_platform=ats,
                    default_company=slug.title(),
                    confidence=1.0,
                    base_url=str(r.get("base_url") or ""),
                )
                out.append(job)
            return out

        dispatcher = AdaptiveDispatcher(
            max_concurrency=min(4, max(1, len(boards))),
            per_origin_concurrency=2,
            max_attempts=2,
            backoff_sec=0.2,
            rate_limit_cooldown_sec=5.0,
            admission=self.admission,
        )
        outcomes, dstats = dispatcher.run(boards, worker)
        seen: set[str] = set()
        board_counts: dict[str, int] = {}
        empty_boards: list[dict[str, Any]] = []
        for outcome in outcomes:
            board = outcome.item if isinstance(outcome.item, dict) else {}
            board_key = f"{board.get('ats')}:{board.get('slug')}"
            if not outcome.ok:
                stats["errors"] += 1
                result.errors.append(f"{outcome.item}: {outcome.error}")
                board_counts[board_key] = 0
                empty_boards.append({**board, "_api_error": True})
                continue
            stats["fetched"] += 1
            n_jobs = 0
            for job in outcome.result or []:
                if job.job_key in seen:
                    continue
                seen.add(job.job_key)
                result.jobs.append(job)
                n_jobs += 1
            board_counts[board_key] = n_jobs
            if n_jobs == 0:
                empty_boards.append(board)
        stats["jobs"] = len(result.jobs)
        stats["board_counts"] = board_counts
        stats["empty_boards"] = empty_boards
        stats["dispatcher"] = dstats.to_dict()
        if stats["errors"] and not result.jobs:
            # every board failing is retryable (transient network / TLS)
            if dstats.failed == len(boards):
                raise RetryableError(f"all {len(boards)} boards failed", retryable=True)
        result.stats = stats
        result.elapsed_sec = time.time() - started
        return result
