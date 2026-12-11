"""Scrape Wellfound job IDs across configured roles and international locations into queue/wellfound.jsonl."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.browser import get_context
from core.common.logger import get_logger
from core.platforms.wellfound import search_jobs

logger = get_logger(__name__)


def load_existing_ids(queue_path: Path) -> set[str]:
    """Read existing job IDs from a JSONL queue file."""
    ids: set[str] = set()
    if not queue_path.exists():
        return ids
    with queue_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            raw = line.strip()
            if not raw:
                continue
            try:
                item = json.loads(raw)
                job_id = str(item.get("id") or "").strip()
                if job_id:
                    ids.add(job_id)
            except json.JSONDecodeError:
                continue
    return ids


def scrape_to_queue(
    config: dict[str, Any],
    queue_path: str = "queue/wellfound.jsonl",
    profile_dir: str = "./user_data",
) -> int:
    """Scrape Wellfound across configured roles/locations and append unique jobs to queue/wellfound.jsonl."""
    wf_cfg = (config.get("wellfound") or {}).get("search") or {}
    roles = wf_cfg.get("roles") or [wf_cfg.get("role", "software-engineer")]
    locations = wf_cfg.get("locations") or [wf_cfg.get("location", "remote")]

    target = Path(queue_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing_ids = load_existing_ids(target)

    added = 0
    with get_context(profile_dir=profile_dir, headless=False, keep_open=True) as (_ctx, page):
        with target.open("a", encoding="utf-8") as handle:
            for role in roles:
                for location in locations:
                    combo_filters = dict(wf_cfg)
                    combo_filters["role"] = role
                    combo_filters["location"] = location
                    jobs = search_jobs(page, filters=combo_filters)
                    for job in jobs:
                        job_id = str(job.get("id") or "").strip()
                        if not job_id or job_id in existing_ids:
                            continue
                        existing_ids.add(job_id)
                        handle.write(json.dumps(job, ensure_ascii=False) + "\n")
                        added += 1
                    handle.flush()

    logger.info("Appended %d new jobs to %s", added, target)
    return added


def main() -> int:
    """CLI entry point for scraping Wellfound jobs."""
    parser = argparse.ArgumentParser(description="Scrape Wellfound job listings into queue/wellfound.jsonl.")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--queue", default="queue/wellfound.jsonl", help="Output JSONL queue path")
    args = parser.parse_args()

    config_path = Path(args.config)
    with config_path.open("r", encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}

    added = scrape_to_queue(config=config, queue_path=args.queue)
    print(f"Added {added} new Wellfound jobs to {args.queue}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
