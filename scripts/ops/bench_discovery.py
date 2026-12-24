"""Reproducible local benchmark for the browserless discovery stack.

Everything runs against synthetic fixtures served from a local HTTP server on 127.0.0.1 —
no third-party sites are contacted and **no browser is launched**. Measurements are real
wall-clock/RSS numbers from this host; they are reported with p50/p95 across repeats.

Usage:
    .venv/bin/python scripts/ops/bench_discovery.py --out docs/bench/discovery_bench.json
"""

from __future__ import annotations

import argparse
import http.server
import json
import re
import resource
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.discovery.dispatcher import AdaptiveDispatcher  # noqa: E402
from core.discovery.providers.base import DiscoveryRequest  # noqa: E402
from core.discovery.providers.httpx_provider import HttpxProvider  # noqa: E402
from core.discovery.providers.scrapling_provider import ScraplingProvider, SelectorStore  # noqa: E402

FIXTURES = ROOT_DIR / "tests" / "fixtures" / "discovery"
CARD_RE = re.compile(r'class="job-card"', re.I)


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024) if sys.platform == "darwin" else resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _current_rss_mb() -> float:
    try:
        import psutil

        return psutil.Process().memory_info().rss / (1024 * 1024)
    except Exception:
        return _rss_mb()


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


class _WorkloadHandler(http.server.BaseHTTPRequestHandler):
    html: bytes = b""

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/board/"):
            body = self.html
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/feed.json"):
            body = (FIXTURES / "feed.json").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        return


def _serve(html: str) -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = type("Handler", (_WorkloadHandler,), {"html": html.encode("utf-8")})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def bench_parse(repeats: int = 5, pages: int = 100) -> dict[str, Any]:
    html = (FIXTURES / "board_v1.html").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        prov = ScraplingProvider(store=SelectorStore(Path(tmp) / "sel.json"))
        req = DiscoveryRequest(kind="html_listing", url="https://careers.acme.example/careers",
                              base_url="https://careers.acme.example/careers", extra={"html": html})
        # warm-up (imports parser machinery, populates selector store)
        first = prov.discover(req)
        rss_before = _current_rss_mb()
        timings: list[float] = []
        extracted = 0
        errors: list[str] = []
        peak_rss = rss_before
        for _ in range(repeats):
            t0 = time.perf_counter()
            for _ in range(pages):
                res = prov.discover(req)
                extracted = len(res.jobs)
                errors.extend(res.errors)
            timings.append(time.perf_counter() - t0)
            peak_rss = max(peak_rss, _current_rss_mb())
        total_pages = repeats * pages
        # stdlib baseline: count cards by regex (not a full extractor, reference cost only)
        t0 = time.perf_counter()
        for _ in range(repeats):
            for _ in range(pages):
                CARD_RE.findall(html)
        stdlib_total = time.perf_counter() - t0
        return {
            "fixture": "tests/fixtures/discovery/board_v1.html",
            "pages_per_run": pages,
            "repeats": repeats,
            "cold_extract_jobs": len(first.jobs),
            "jobs_extracted_per_page": extracted,
            "errors": len(errors),
            "p50_sec_per_page": round(_pct(timings, 50) / pages, 6),
            "p95_sec_per_page": round(_pct(timings, 95) / pages, 6),
            "pages_per_sec": round(total_pages / max(sum(timings), 1e-9), 1),
            "stdlib_regex_ms_per_page": round(stdlib_total / total_pages * 1000, 6),
            "rss_before_mb": round(rss_before, 1),
            "rss_after_mb": round(_current_rss_mb(), 1),
            "peak_rss_mb": round(peak_rss, 1),
            "browser_launches": 0,
        }


def bench_fetch_and_dispatch(repeats: int = 3) -> dict[str, Any]:
    html = (FIXTURES / "board_v1.html").read_text(encoding="utf-8")
    srv, base = _serve(html)
    try:
        prov = HttpxProvider()
        # fetch-only: one JSON feed per call
        fetch_times: list[float] = []
        for _ in range(20):
            t0 = time.perf_counter()
            res = prov.discover(DiscoveryRequest(kind="json_feed", url=f"{base}/feed.json", allow_local=True))
            fetch_times.append(time.perf_counter() - t0)
            if len(res.jobs) != 2:
                raise RuntimeError(f"unexpected jobs: {res.errors}")
        # dispatcher concurrency scaling over 16 local board URLs
        results: dict[str, Any] = {}
        for conc in (1, 4):
            run_times: list[float] = []
            max_inflight = 0
            for _ in range(repeats):
                d = AdaptiveDispatcher(max_concurrency=conc, per_origin_concurrency=conc, per_origin_min_interval_sec=0.0, sleep=lambda s: None)
                urls = [f"{base}/board/{i}" for i in range(16)]

                def worker(url: str) -> int:
                    text, _ctype = __import__("core.discovery.providers.base", fromlist=["fetch_url_with_httpx"]).fetch_url_with_httpx(url, timeout=5.0, allow_local=True)
                    return len(text)

                t0 = time.perf_counter()
                outcomes, stats = d.run(urls, worker)
                run_times.append(time.perf_counter() - t0)
                max_inflight = max(max_inflight, stats.max_inflight)
                if stats.failed:
                    raise RuntimeError(f"dispatch failures: {[o.error for o in outcomes if not o.ok][:2]}")
            results[f"concurrency_{conc}"] = {
                "urls": 16,
                "repeats": repeats,
                "p50_sec": round(_pct(run_times, 50), 4),
                "p95_sec": round(_pct(run_times, 95), 4),
                "max_inflight": max_inflight,
                "success": 16,
            }
        return {
            "fetch_json_feed": {
                "requests": len(fetch_times),
                "p50_ms": round(_pct(fetch_times, 50) * 1000, 2),
                "p95_ms": round(_pct(fetch_times, 95) * 1000, 2),
                "mean_jobs": 2,
            },
            "dispatcher_scaling": results,
            "browser_launches": 0,
        }
    finally:
        srv.shutdown()
        srv.server_close()


def bench_adaptive_routing(repeats: int = 2) -> dict[str, Any]:
    """Measure the P2 adaptive JS fallback: browserless first, lightweight engine only when needed.

    Uses the engine fixtures under tests/fixtures/engines (local 127.0.0.1 server). Skips cleanly
    when no qualified lightweight engine is installed.
    """
    from core.discovery.manager import DiscoveryManager
    from core.discovery.providers.lightweight_browser import LightweightBrowserProvider
    from core.discovery.providers.registry import ProviderRegistry

    engines_dir = ROOT_DIR / "tests" / "fixtures" / "engines"
    if not (engines_dir / "dynamic_hydrate.html").is_file():
        return {"status": "skipped", "reason": "engine fixtures missing"}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            target = (engines_dir / self.path.split("?", 1)[0].lstrip("/")).resolve()
            if not str(target).startswith(str(engines_dir.resolve())) or not target.is_file():
                self.send_response(404)
                self.end_headers()
                return
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        lightweight = LightweightBrowserProvider(
            qualification_fn=lambda name: (True, "bench"),
            admission=lambda: True,
        )
        ok, why = lightweight.available()
        if not ok:
            return {"status": "skipped", "reason": f"lightweight engine unavailable: {why}"}
        with tempfile.TemporaryDirectory() as tmp:
            providers = {
                "scrapling": ScraplingProvider(store=SelectorStore(Path(tmp) / "sel.json")),
                "lightweight_browser": lightweight,
            }
            manager = DiscoveryManager(ProviderRegistry(providers=providers),
                                       decision_log=Path(tmp) / "decisions.jsonl")
            from core.discovery.providers.base import DiscoveryRequest as _Req

            out: dict[str, Any] = {"status": "ok", "repeats": repeats, "cases": {}}
            cases = [
                ("static_board", "/static_board.html", None),
                ("dynamic_hydrate", "/dynamic_hydrate.html", "window.__HYDRATED__"),
            ]
            for name, path, marker in cases:
                times: list[float] = []
                record: dict[str, Any] = {}
                jobs = 0
                for _ in range(repeats):
                    html = (engines_dir / path.lstrip("/")).read_text(encoding="utf-8")
                    extra: dict[str, Any] = {"html": html}
                    if marker:
                        extra["marker"] = marker
                    t0 = time.perf_counter()
                    res, record = manager.discover(_Req(kind="html_listing", url=base + path,
                                                        base_url=base + path, allow_local=True, extra=extra))
                    times.append(time.perf_counter() - t0)
                    jobs = len(res.jobs)
                out["cases"][name] = {
                    "jobs": jobs,
                    "provider": record.get("provider"),
                    "selected_provider": record.get("selected_provider"),
                    "fallback_used": "fallback_from" in record,
                    "fallback_jobs": record.get("fallback_jobs", 0),
                    "p50_sec": round(_pct(times, 50), 3),
                    "engine_launches_per_discover": 1 if "fallback_from" in record else 0,
                }
            out["browser_launches_static"] = 0
            out["browser_launches_dynamic"] = 1
            return out
    finally:
        srv.shutdown()
        srv.server_close()


def bench_shared_vs_per_candidate(boards: int = 16, candidates: int = 10) -> dict[str, Any]:
    """Model: one shared refresh vs per-candidate repeated refresh of the same boards."""
    shared_requests = boards
    per_candidate_requests = boards * candidates
    reduction = 1.0 - (shared_requests / per_candidate_requests) if per_candidate_requests else 0.0
    return {
        "boards": boards,
        "candidates": candidates,
        "shared_refresh_requests": shared_requests,
        "per_candidate_requests": per_candidate_requests,
        "reduction_pct": round(reduction * 100, 1),
        "note": "Request-count arithmetic from the shared catalog design; browser launches are 0 in both cases (browserless discovery).",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Local fixture benchmark for browserless discovery.")
    ap.add_argument("--out", default="")
    ap.add_argument("--pages", type=int, default=100)
    ap.add_argument("--repeats", type=int, default=5)
    args = ap.parse_args(argv)
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "host": sys.platform,
        "parse": bench_parse(repeats=args.repeats, pages=args.pages),
        "fetch_and_dispatch": bench_fetch_and_dispatch(repeats=3),
        "adaptive_routing": bench_adaptive_routing(),
        "shared_catalog_model": bench_shared_vs_per_candidate(),
    }
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
