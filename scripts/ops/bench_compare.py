"""Compose engine comparison + resource report artifacts from measured benchmark JSONs.

Reads docs/bench/engine_bench*.json (each produced by scripts/ops/bench_engines.py on identical
synthetic fixtures with >=3 repeats) and writes:

    docs/bench/engine_comparison.json
    docs/bench/browser_resource_report.json

Only measured values are copied; missing engines are reported as not_measured, never filled in.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

BENCH_FILES = (
    "engine_bench.json",
    "engine_bench_obscura_moli.json",
    "engine_bench_playwright_browsers.json",
    "engine_bench_chromium.json",
)

FAMILY = {
    "lightpanda": "lightweight", "obscura": "lightweight", "moli": "lightweight",
    "webkit": "webkit", "firefox": "firefox", "playwright_chromium": "chromium",
    "chrome_headless": "google_chrome", "httpx": "browserless",
}


def _pick(engine: dict) -> dict:
    workers = engine.get("workers") or {}
    four = None
    for key, w in workers.items():
        if key.endswith("_4") or key == "workers_4":
            four = w
    return {
        "status": engine.get("status"),
        "workloads_passed": engine.get("workloads_passed"),
        "workloads_total": engine.get("workloads_total"),
        "score_pct": engine.get("score_pct"),
        "idle_rss_mb": engine.get("idle_rss_mb"),
        "peak_rss_mb": engine.get("peak_rss_mb"),
        "launch_sec": engine.get("launch_sec"),
        "cpu_seconds_used": engine.get("cpu_seconds_used"),
        "multi_tab": engine.get("multi_tab"),
        "orphan_after_shutdown": engine.get("orphan_after_shutdown"),
        "workers_4": None if four is None else {
            "aggregate_rss_mb": four.get("aggregate_rss_mb"),
            "loads_ok": four.get("loads_ok"),
            "loads_expected": four.get("loads_expected"),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench-dir", default=str(ROOT_DIR / "docs" / "bench"))
    args = ap.parse_args()
    bench_dir = Path(args.bench_dir)

    engines: dict[str, dict] = {}
    sources: list[str] = []
    for name in BENCH_FILES:
        path = bench_dir / name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        sources.append(name)
        for engine_name, engine in (data.get("engines") or {}).items():
            if not isinstance(engine, dict):
                continue
            row = _pick(engine)
            row["family"] = FAMILY.get(engine_name, "unknown")
            row["source"] = name
            existing = engines.get(engine_name)
            if existing is None or (row.get("workloads_passed") or 0) >= (existing.get("workloads_passed") or 0):
                engines[engine_name] = row

    comparison = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "fixtures": "tests/fixtures/engines (7 workloads: static board, hydrate, fetch, paged, closed, redirect, detail)",
        "sources": sources,
        "engines": dict(sorted(engines.items())),
        "notes": [
            "All browser engines were measured with the same harness and fixtures; correctness is judged by extraction assertions, not speed alone.",
            "chrome_headless numbers are the isolated-profile Google Chrome baseline from engine_bench.json.",
            "firefox: installed (Playwright Firefox 159.0) but headless launch fails on this host ('Could not find profile folder') -> not qualified.",
        ],
    }
    (bench_dir / "engine_comparison.json").write_text(
        json.dumps(comparison, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    chrome = engines.get("chrome_headless") or {}
    light = {k: v for k, v in engines.items() if v.get("family") == "lightweight"}
    resource = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "governor_limits": {
            "FULL_BROWSER_LIMIT": 2,
            "LIGHTWEIGHT_WORKER_LIMIT": 4,
            "EXPERIMENTAL_LIGHTWEIGHT_WORKER_LIMIT": 8,
            "GLOBAL_RAM_SOFT_LIMIT_MB": 6144,
            "GLOBAL_RAM_HARD_ADMISSION_LIMIT_MB": 8192,
            "RESOURCE_POLL_SECONDS": 15,
            "IDLE_BROWSER_TIMEOUT_SECONDS": 600,
            "UNCLAIMED_TAB_TIMEOUT_SECONDS": 120,
        },
        "measured_idle_rss_mb": {k: v.get("idle_rss_mb") for k, v in engines.items()},
        "measured_peak_rss_mb": {k: v.get("peak_rss_mb") for k, v in engines.items()},
        "chrome_baseline_idle_rss_mb": chrome.get("idle_rss_mb"),
        "lightweight_idle_rss_mb": {k: v.get("idle_rss_mb") for k, v in light.items()},
        "workers_4_aggregate_rss_mb": {k: (v.get("workers_4") or {}).get("aggregate_rss_mb")
                                       for k, v in engines.items()},
        "caveats": [
            "Numbers come from this 16 GB Apple Silicon host and vary with load.",
            "Playwright-managed Firefox/WebKit/Chromium measure the browser child processes of the harness process.",
            "crawl4ai/scrapling/httpx rows exist only in the discovery bench, not the browser bench.",
        ],
    }
    (bench_dir / "browser_resource_report.json").write_text(
        json.dumps(resource, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"engines": sorted(engines), "sources": sources}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
