"""Controlled read-only discovery-routing benchmark (real public jobs, no login, no writes).

Runs the production browserless discovery routine in a throw-away state root against a small
list of PUBLIC ATS boards and one public JavaScript-rendered career page, so the routing
hierarchy (official API -> HTTPX -> static HTML -> qualified lightweight browser) is exercised
end to end. Dry-run only: no catalog writes, no candidate data, no application activity.

    .venv/bin/python scripts/ops/bench_discovery_routing.py --out docs/bench/discovery_routing.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

DEFAULT_BOARDS = {"greenhouse": ["stripe", "figma"], "lever": [], "ashby": []}
DEFAULT_CAREER_PAGES = [{"url": "https://boards.greenhouse.io/anthropic", "company": "Anthropic"}]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "discovery_routing.json"))
    ap.add_argument("--engine", default=os.environ.get("MK_LIGHTWEIGHT_ENGINE", "lightpanda"))
    args = ap.parse_args()

    from core.automation import engine_metrics
    from core.automation.browser_config import load_browser_config
    from core.discovery import routine_step

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        cfg_path = root / "config.yaml"
        lines = ["ats_boards:"]
        for fam, slugs in DEFAULT_BOARDS.items():
            lines.append(f"  {fam}: [{', '.join(slugs)}]")
        lines.append("  career_pages:")
        for page in DEFAULT_CAREER_PAGES:
            lines.append(f"    - url: {page['url']}")
            lines.append(f"      company: {page['company']}")
        cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.environ["MK_LIGHTWEIGHT_ENGINE"] = args.engine
        _set_metrics = not os.environ.get("MK_ENGINE_METRICS")
        if _set_metrics:
            os.environ["MK_ENGINE_METRICS"] = str(root / "logs" / "browser" / "engine_metrics.jsonl")
        try:
            from core.orchestration.resources import ResourceGovernor

            gov = ResourceGovernor()
            gov.sample(force=True)
            report = routine_step.run_browserless_discovery(
                root=root, config_path=cfg_path, governor=gov, titles="all",
                browser_fallback=True, max_fallback_boards=4,
                browser_config=load_browser_config(root),
            )
            metrics = engine_metrics.summarize(root)
        finally:
            if _set_metrics:
                os.environ.pop("MK_ENGINE_METRICS", None)
            os.environ.pop("MK_LIGHTWEIGHT_ENGINE", None)

    fb = report.get("browser_fallback") or {}
    requests_by_provider: dict[str, dict[str, int]] = {}
    for req in fb.get("requests") or []:
        key = req.get("provider") or "unknown"
        row = requests_by_provider.setdefault(key, {"requests": 0, "successful": 0, "failed": 0, "fallbacks": 0})
        row["requests"] += 1
        if req.get("jobs", 0) > 0:
            row["successful"] += 1
        else:
            row["failed"] += 1
        if req.get("fallback_from"):
            row["fallbacks"] += 1
    engine_requests = int((fb.get("requests_attempted") or 0))
    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dry_run": True,
        "engine_preference": args.engine,
        "boards": DEFAULT_BOARDS,
        "career_pages": DEFAULT_CAREER_PAGES,
        "official_api": {
            "provider": report.get("provider"),
            "jobs": report.get("jobs", 0),
            "errors": report.get("error_count", 0),
            "by_ats": report.get("by_ats", {}),
        },
        "browser_fallback": {
            "requests_attempted": fb.get("requests_attempted", 0),
            "jobs_added": fb.get("jobs_added", 0),
            "engines_used": fb.get("engines_used", []),
            "requests": fb.get("requests", []),
        },
        "routing_table": [
            {"engine": "official_ats", "requests": sum(len(v) for v in DEFAULT_BOARDS.values()),
             "successful": len(report.get("by_ats") or {}), "failed": int(report.get("error_count") or 0),
             "fallbacks": 0},
            *[{"engine": name, **row} for name, row in sorted(requests_by_provider.items())],
        ],
        "engine_metrics": metrics,
        "elapsed_sec": report.get("elapsed_sec"),
        "engine_requests": engine_requests,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out_path), "provider": report.get("provider"),
                      "jobs": report.get("jobs"), "fallback_attempted": fb.get("requests_attempted", 0),
                      "fallback_jobs": fb.get("jobs_added", 0), "engines": fb.get("engines_used", [])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
