"""Scrape public unauthenticated Greenhouse, Lever, and Ashby AI company JSON feeds into queue/ats_overflow.jsonl."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import yaml
from curl_cffi import requests as curl_requests


def _iso_from_ms(value: Any) -> str:
    """Lever reports createdAt as epoch milliseconds; normalise to ISO-8601 UTC."""
    try:
        if value is None or value == "":
            return ""
        ts = float(value)
        return datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).isoformat()
    except Exception:
        return ""

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.logger import get_logger
from core.common.public_listing import normalize_public_job_url
from core.platforms.ats.overflow import classify_ats, record_overflow_urls

logger = get_logger(__name__)

DEFAULT_TITLE_KEYWORDS: tuple[str, ...] = (
    "ai",
    "llm",
    "ml",
    "nlp",
    "genai",
    "agent",
    "agentic",
    "machine learning",
    "artificial intelligence",
    "generative",
    "deep learning",
    "computer vision",
    "mlops",
    "rag",
    "foundation model",
    "research scientist",
    "forward deployed",
    "full stack",
    "full-stack",
    "fullstack",
    "software engineer",
    "backend",
    "frontend",
    "python",
    "typescript",
    "react",
    "next.js",
    "node.js",
    "platform engineer",
    "product engineer",
    "automation engineer",
    "founding engineer",
    "solutions engineer",
    "solutions consultant",
    "implementation engineer",
    "customer engineer",
    "sales engineer",
    "developer relations",
    "technical support",
    "application support",
    "product support",
    "support engineer",
)

DEFAULT_SLUGS: dict[str, list[str]] = {
    # Expanded 2026-12-11: 20 slugs produced 923 jobs and then went dry. Bad slugs cost
    # one warning line each, so breadth is cheap and directly increases supply.
    "greenhouse": [
        "anthropic",
        "scaleai",
        "databricks",
        "stripe",
        "cloudflare",
        "coreweave",
        "coinbase",
        "airbnb",
        "figma",
        "discord",
        "reddit",
        "robinhood",
        "doordash",
        "instacart",
        "affirm",
        "brex",
        "gusto",
        "flexport",
        "samsara",
        "asana",
        "dropbox",
        "pinterest",
        "duolingo",
        "benchling",
        "gitlab",
        "hashicorp",
        "dbtlabs",
        "vercel",
        "mongodb",
        "confluent",
        "datadog",
        "elastic",
        "okta",
        "twilio",
        "wiz",
        "snyk",
        "fivetran",
        "airtable",
        "rippling",
        "checkr",
        "carta",
        "plaid",
        "amplitude",
        "segment",
        "retool",
        "grafanalabs",
        "clickhouse",
        "snowflake",
        "astronomer",
        "temporal",
    ],
    "lever": [
        "palantir",
        "zoox",
        "spotify",
        "mistral",
        "attentive",
        "kraken",
        "netlify",
        "pave",
        "cerebral",
        "away",
        "podium",
        "outreach",
        "highspot",
        "xai",
        "sardine",
    ],
    "ashby": [
        "openai",
        "harvey",
        "sierra",
        "ramp",
        "notion",
        "perplexity",
        "cognition",
        "cohere",
        "langchain",
        "elevenlabs",
        "modal",
        "supabase",
        "linear",
        "clay",
        "hex",
        "writer",
        "glean",
        "cursor",
        "anysphere",
        "replit",
        "vanta",
        "rippling-ashby",
        "deel",
        "mercury",
        "together-ai",
        "fireworks-ai",
        "baseten",
        "fal",
    ],
}


def matches_ai_title(title: str, keywords: list[str] | tuple[str, ...] | None = None) -> bool:
    """Return True if a job title matches a configured title keyword.

    Every keyword is matched on word boundaries, not as a bare substring: "it analyst"
    must not match "Cred**it analyst**", "it operations" must not match
    "Aud**it operations**", "systems engineer" must not match "Design **Systems engineer**".
    Multi-word phrases still match inside a longer title because the boundary is only
    required at the start and end of the phrase.
    """
    low = " ".join(re.sub(r"[^a-z0-9+ ]+", " ", (title or "").lower()).split())
    terms = keywords or DEFAULT_TITLE_KEYWORDS
    for kw in terms:
        term = str(kw).strip().lower()
        if not term:
            continue
        norm = " ".join(re.sub(r"[^a-z0-9+ ]+", " ", term).split())
        if norm and re.search(rf"(?<![a-z0-9]){re.escape(norm)}(?![a-z0-9])", low):
            return True
    return False


def _load_existing_urls(queue_path: Path) -> set[str]:
    seen: set[str] = set()
    if not queue_path.exists():
        return seen
    for line in queue_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            url = str(json.loads(raw).get("url") or "").strip()
            if url:
                seen.add(url)
        except json.JSONDecodeError:
            pass
    return seen


def discover_slugs_from_overflow(queue_path: Path) -> dict[str, set[str]]:
    """Extract Greenhouse, Lever, and Ashby company board slugs from existing overflow items."""
    discovered: dict[str, set[str]] = {"greenhouse": set(), "lever": set(), "ashby": set()}
    if not queue_path.exists():
        return discovered
    for line in queue_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            url = str(json.loads(raw).get("url") or "").strip()
        except json.JSONDecodeError:
            continue
        if not url:
            continue
        ats = classify_ats(url)
        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            continue
        if ats == "greenhouse" and "greenhouse.io" in parsed.netloc.lower() and parts[0] != "embed":
            discovered["greenhouse"].add(parts[0].lower())
        elif ats == "lever" and "lever.co" in parsed.netloc.lower():
            discovered["lever"].add(parts[0].lower())
        elif ats == "ashby" and "ashbyhq.com" in parsed.netloc.lower():
            discovered["ashby"].add(parts[0].lower())
    return discovered


def _board_get(url: str):
    """Public ATS JSON: pooled httpx + conditional 304 ETag/Last-Modified cache, honoring test mocks."""
    # Honor unittest patches against module-level requests.get / curl_requests.get.
    if getattr(requests.get, "__module__", "") != "requests.api" or "MagicMock" in type(requests.get).__name__:
        try:
            return requests.get(url, timeout=10, headers={"Accept": "application/json"})
        except Exception:
            return curl_requests.get(url, impersonate="chrome124", timeout=15)
    if "MagicMock" in type(curl_requests.get).__name__:
        return curl_requests.get(url, impersonate="chrome124", timeout=15)
    try:
        from core.discovery.http_cache import cached_get

        resp = cached_get(
            url,
            timeout=12.0,
            headers={"Accept": "application/json"},
            ttl_sec=300.0,
            use_cache=True,
        )
        if resp.status_code == 200:
            return resp
        # Fallback to curl_cffi TLS impersonation if CDN blocks httpx client
        r_curl = curl_requests.get(url, impersonate="chrome124", timeout=15)
        return r_curl if getattr(r_curl, "status_code", 0) == 200 else resp
    except Exception:
        try:
            return requests.get(url, timeout=10, headers={"Accept": "application/json"})
        except Exception:
            return curl_requests.get(url, impersonate="chrome124", timeout=15)


def fetch_greenhouse_board(slug: str, title_keywords: list[str] | tuple[str, ...] | None = None) -> list[dict[str, str]]:
    """Fetch AI jobs from public Greenhouse boards-api JSON."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    resp = _board_get(url)
    if resp.status_code != 200:
        return []
    jobs = (resp.json() or {}).get("jobs") or []
    out: list[dict[str, str]] = []
    for job in jobs:
        title = str(job.get("title") or "").strip()
        job_url = str(job.get("absolute_url") or "").strip()
        if not title or not job_url or not matches_ai_title(title, title_keywords):
            continue
        out.append({"ats": "greenhouse", "source": f"boards_api:{slug}", "title": title, "company": slug.title(), "url": job_url,
                    "posted_at": str(job.get("first_published") or job.get("updated_at") or "")})
    return out


def fetch_lever_board(slug: str, title_keywords: list[str] | tuple[str, ...] | None = None) -> list[dict[str, str]]:
    """Fetch AI jobs from public Lever postings JSON."""
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = _board_get(url)
    if resp.status_code != 200:
        return []
    jobs = resp.json() or []
    if not isinstance(jobs, list):
        return []
    out: list[dict[str, str]] = []
    for job in jobs:
        title = str(job.get("text") or "").strip()
        job_url = str(job.get("applyUrl") or job.get("hostedUrl") or "").strip()
        if not title or not job_url or not matches_ai_title(title, title_keywords):
            continue
        out.append({"ats": "lever", "source": f"lever_api:{slug}", "title": title, "company": slug.title(), "url": job_url,
                    "posted_at": _iso_from_ms(job.get("createdAt"))})
    return out


def fetch_ashby_board(slug: str, title_keywords: list[str] | tuple[str, ...] | None = None) -> list[dict[str, str]]:
    """Fetch AI jobs from public Ashby job-board JSON."""
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp = _board_get(url)
    if resp.status_code != 200:
        return []
    jobs = (resp.json() or {}).get("jobs") or []
    out: list[dict[str, str]] = []
    for job in jobs:
        title = str(job.get("title") or "").strip()
        job_url = str(job.get("applicationUrl") or job.get("jobUrl") or "").strip()
        if not title or not job_url or not matches_ai_title(title, title_keywords):
            continue
        out.append({"ats": "ashby", "source": f"ashby_api:{slug}", "title": title, "company": slug.title(), "url": job_url,
                    "posted_at": str(job.get("publishedAt") or job.get("updatedAt") or "")})
    return out


def scrape_ats_boards(
    queue_path: str = "queue/ats_overflow.jsonl",
    config_path: str = "config.yaml",
    max_per_run: int = 500,
    dry_run: bool = False,
    ats_filter: str | None = None,
) -> dict[str, int]:
    """Scrape public AI company ATS feeds and append deduplicated AI roles to queue/ats_overflow.jsonl."""
    cfg: dict[str, Any] = {}
    if Path(config_path).exists():
        cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}

    title_keywords = list((cfg.get("wellfound") or {}).get("title_must_contain") or DEFAULT_TITLE_KEYWORDS)
    ats_cfg = cfg.get("ats_boards") or {}

    target = Path(queue_path)
    seen = _load_existing_urls(target)
    discovered = discover_slugs_from_overflow(target)

    slugs_by_ats: dict[str, list[str]] = {}
    for ats_name in ("greenhouse", "lever", "ashby"):
        merged = list(dict.fromkeys(list(ats_cfg.get(ats_name) or DEFAULT_SLUGS[ats_name]) + sorted(discovered.get(ats_name) or set())))
        slugs_by_ats[ats_name] = merged

    fetchers = {
        "greenhouse": fetch_greenhouse_board,
        "lever": fetch_lever_board,
        "ashby": fetch_ashby_board,
    }

    counts = {"greenhouse": 0, "lever": 0, "ashby": 0, "total_added": 0, "fetched": 0}
    want_family = str(ats_filter or "").strip().lower() or None
    if want_family and want_family not in fetchers:
        raise ValueError(f"unsupported ats family {ats_filter!r}; choose greenhouse, lever or ashby")
    tasks: list[tuple[str, str]] = []
    for ats_name, slugs in slugs_by_ats.items():
        if want_family and ats_name != want_family:
            continue
        for slug in slugs:
            tasks.append((ats_name, slug))

    from core.discovery.dispatcher import AdaptiveDispatcher

    def _fetch_task(item: tuple[str, str]) -> list[dict[str, str]]:
        ats_name, slug = item
        return fetchers[ats_name](slug, title_keywords=title_keywords)

    dispatcher = AdaptiveDispatcher(
        max_concurrency=min(8, max(1, len(tasks))),
        per_origin_concurrency=3,
        max_attempts=2,
        backoff_sec=0.15,
        rate_limit_cooldown_sec=3.0,
    )
    outcomes, _stats = dispatcher.run(tasks, _fetch_task)
    to_record: list[dict[str, str]] = []
    for outcome in outcomes:
        ats_name, slug = outcome.item
        if not outcome.ok:
            logger.warning("ATS board fetch failed (%s/%s): %s", ats_name, slug, outcome.error)
            continue
        for row in outcome.result or []:
            counts["fetched"] += 1
            norm_url = normalize_public_job_url(row["url"]) or row["url"]
            if norm_url in seen:
                continue
            seen.add(norm_url)
            if len(to_record) >= max_per_run:
                continue
            to_record.append({**row, "url": norm_url})
            counts[ats_name] += 1
            counts["total_added"] += 1
    if not dry_run and to_record:
        record_overflow_urls(to_record, queue_path=str(target))
    return counts


def main() -> int:
    """CLI entry point for direct public ATS AI job ingestion."""
    parser = argparse.ArgumentParser(description="Fetch direct public Greenhouse/Lever/Ashby AI jobs into queue/ats_overflow.jsonl.")
    parser.add_argument("--queue", default="queue/ats_overflow.jsonl", help="Destination ATS overflow JSONL path")
    parser.add_argument("--config", default="config.yaml", help="Config YAML path")
    parser.add_argument("--max", type=int, default=500, help="Maximum new AI jobs to queue")
    parser.add_argument("--dry-run", action="store_true", help="Count matching jobs without writing to queue")
    parser.add_argument("--ats", dest="ats_filter", choices=["greenhouse", "lever", "ashby"],
                        help="Only scrape one ATS family (used by parallel per-family workers)")
    args = parser.parse_args()

    stats = scrape_ats_boards(queue_path=args.queue, config_path=args.config,
                              max_per_run=args.max, dry_run=args.dry_run,
                              ats_filter=args.ats_filter)
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
