"""Reproducible benchmark of headless browser engines on local fixtures.

Measures, with the *same* Python harness and the *same* extraction JS (``JOB_CARDS_JS``):
  * cold launch (subprocess spawn -> CDP ready) and Playwright CDP connect time
  * per-workload navigation / wait / extraction latency (repeats -> p50, p95)
  * extraction correctness against expected fixture output (static, hydration, fetch,
    client-side pagination, closed vacancy, JS redirect, job detail)
  * idle and peak process-tree RSS, CPU seconds
  * multi-tab throughput (3 pages in one engine)
  * multi-worker scaling (1/2/4 engine processes) with aggregate RSS
  * graceful shutdown time and orphan-process check

Everything is local: fixtures are served from 127.0.0.1 on an ephemeral port. No third-party
site is contacted, no candidate data is touched, nothing is submitted.

Usage:
    .venv/bin/python scripts/ops/bench_engines.py --out docs/bench/engine_bench.json
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.automation.engines import JOB_CARDS_JS, create_engine  # noqa: E402
from core.automation.engines.process_manager import BrowserProcessManager  # noqa: E402

FIXTURES = ROOT_DIR / "tests" / "fixtures" / "engines"
CARD_RE = re.compile(r'class="job-card"')
ENGINE_NAMES = ("chrome_headless", "lightpanda", "obscura", "moli", "firefox", "webkit", "playwright_chromium")


# --------------------------------------------------------------------------- fixture server
class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].lstrip("/")
        if path == "api/jobs.json":
            path = "jobs.json"
        target = (FIXTURES / path).resolve()
        if not str(target).startswith(str(FIXTURES.resolve())) or not target.is_file():
            self.send_response(404)
            self.end_headers()
            return
        body = target.read_bytes()
        ctype = "application/json" if target.suffix == ".json" else "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence
        return


def start_fixture_server() -> tuple[http.server.ThreadingHTTPServer, str]:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


# ------------------------------------------------------------------------------- workloads
WORKLOADS: list[dict[str, Any]] = [
    {"name": "static_board", "path": "/static_board.html", "expect_cards": 6,
     "expect_titles": ["AI Engineer", "Data Engineer", "Cloud Support Engineer", "ML Platform Engineer", "DevOps Engineer", "Backend Engineer (Python)"]},
    {"name": "dynamic_hydrate", "path": "/dynamic_hydrate.html", "expect_cards": 4, "marker": "window.__HYDRATED__"},
    {"name": "dynamic_fetch", "path": "/dynamic_fetch.html", "expect_cards": 5, "marker": "window.__FETCH_DONE__"},
    {"name": "dynamic_paged_2", "path": "/dynamic_paged.html#page-2", "expect_cards": 2, "expect_ids": ["PG-3003", "PG-3004"]},
    {"name": "dynamic_closed", "path": "/dynamic_closed.html", "expect_closed": True, "marker": "window.__CLOSED__"},
    {"name": "js_redirect", "path": "/js_redirect.html", "expect_cards": 6, "expect_final_path": "/static_board.html"},
    {"name": "job_detail", "path": "/job_detail.html", "expect_title": "AI Engineer — Acme Careers",
     "expect_apply_href": "https://boards.greenhouse.io/acme/jobs/123"},
]


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def _sample_page(engine: Any, page: Any) -> dict[str, Any]:
    data = engine.evaluate_javascript(page, JOB_CARDS_JS)
    if not isinstance(data, dict):
        data = {}
    return {
        "url": data.get("href") or page.url,
        "title": data.get("title") or "",
        "cards": data.get("cards") or [],
        "closed": bool(data.get("closed")),
        "vacancy_status": data.get("vacancy_status") or "",
        "closed_notice": data.get("closed_notice") or "",
        "apply_href": data.get("apply_href") or "",
    }


def check_expectations(workload: dict[str, Any], sample: dict[str, Any], final_url: str) -> list[str]:
    problems: list[str] = []
    if "expect_cards" in workload and len(sample["cards"]) != workload["expect_cards"]:
        problems.append(f"cards {len(sample['cards'])} != {workload['expect_cards']}")
    if "expect_titles" in workload:
        titles = [c.get("title", "").strip() for c in sample["cards"]]
        if titles != workload["expect_titles"]:
            problems.append(f"titles mismatch: {titles[:3]}...")
    if "expect_ids" in workload:
        ids = [c.get("job_id") for c in sample["cards"]]
        if ids != workload["expect_ids"]:
            problems.append(f"ids mismatch: {ids}")
    if workload.get("expect_closed") and not (sample["closed"] or sample["vacancy_status"] == "closed"):
        problems.append("closed state not detected")
    if "expect_final_path" in workload and not final_url.endswith(workload["expect_final_path"]):
        problems.append(f"final url {final_url} not {workload['expect_final_path']}")
    if "expect_title" in workload and sample["title"] != workload["expect_title"]:
        problems.append(f"title {sample['title']!r} != {workload['expect_title']!r}")
    if "expect_apply_href" in workload and sample["apply_href"] != workload["expect_apply_href"]:
        problems.append(f"apply href {sample['apply_href']!r} != {workload['expect_apply_href']!r}")
    if workload["name"] == "dynamic_hydrate" and sample["cards"] and not sample["cards"][0].get("title"):
        problems.append("hydrated cards missing titles")
    return problems


# ------------------------------------------------------------------------------- engine run
def run_single_engine(name: str, base_url: str, *, repeats: int = 3, run_root: Path, allow_local: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"engine": name, "status": "ok", "workloads": {}, "repeats": repeats}
    engine = None
    try:
        manager = BrowserProcessManager(root=run_root)
        kwargs: dict[str, Any] = {
            "manager": manager,
            "profile_dir": run_root / "profiles" / name,
            "log_path": run_root / "logs" / f"{name}.log",
        }
        if name in {"obscura", "moli", "lightpanda"}:
            kwargs["allow_local"] = allow_local
        engine = create_engine(name, **kwargs)
        t0 = time.perf_counter()
        engine.initialize()   # launch + CDP ready
        engine.connect()      # Playwright connect_over_cdp
        result["launch_sec"] = getattr(engine, "_launch_seconds", None)
        result["connect_sec"] = getattr(engine, "_connect_seconds", None)
        result["startup_total_sec"] = round(time.perf_counter() - t0, 3)
        result["capability"] = engine.capability.to_dict()
        time.sleep(0.4)
        idle = engine.get_resource_usage()
        result["idle_rss_mb"] = idle.get("rss_mb", 0.0)
        result["cpu_seconds_start"] = idle.get("cpu_seconds", 0.0)

        peak_rss = result["idle_rss_mb"]
        page = engine.new_page()
        for w in WORKLOADS:
            url = base_url + w["path"]
            nav_times: list[float] = []
            ext_times: list[float] = []
            first_problems: list[str] | None = None
            first_sample: dict[str, Any] = {}
            errors: list[str] = []
            for i in range(repeats):
                try:
                    tn = time.perf_counter()
                    engine.navigate(page, url, timeout=12.0)
                    if w.get("marker"):
                        ok = engine.wait_for_ready(page, timeout=4.0, marker=w["marker"])
                        if not ok:
                            # give the DOM a final chance to settle
                            engine.wait_for_ready(page, timeout=1.5)
                    else:
                        engine.wait_for_ready(page, timeout=4.0)
                    nav = time.perf_counter() - tn
                    te = time.perf_counter()
                    sample = _sample_page(engine, page)
                    ext = time.perf_counter() - te
                    nav_times.append(nav)
                    ext_times.append(ext)
                    if i == 0:
                        first_sample = sample
                        first_problems = check_expectations(w, sample, page.url)
                    peak_rss = max(peak_rss, engine.get_resource_usage().get("rss_mb", 0.0))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{type(exc).__name__}: {str(exc)[:160]}")
                    nav_times.append(float("nan"))
                    ext_times.append(float("nan"))
            clean_nav = [t for t in nav_times if t == t]
            clean_ext = [t for t in ext_times if t == t]
            result["workloads"][w["name"]] = {
                "passed": (not first_problems and not errors),
                "problems": first_problems or [],
                "errors": errors[:2],
                "p50_nav_sec": pct(clean_nav, 50),
                "p95_nav_sec": pct(clean_nav, 95),
                "p50_extract_sec": pct(clean_ext, 50),
                "cards_found": len(first_sample.get("cards") or []),
                "title_found": first_sample.get("title", ""),
            }
        # multi-tab throughput in one engine process
        try:
            pages = [engine.new_page() for _ in range(3)]
            tt = time.perf_counter()
            for p in pages:
                for rel in ("/static_board.html", "/dynamic_hydrate.html", "/dynamic_fetch.html"):
                    engine.navigate(p, base_url + rel, timeout=12.0)
                    engine.wait_for_ready(p, timeout=3.0)
            multi_tab_sec = round(time.perf_counter() - tt, 3)
            for p in pages:
                engine.close_page(p)
            peak_rss = max(peak_rss, engine.get_resource_usage().get("rss_mb", 0.0))
            result["multi_tab"] = {"pages": 3, "loads": 9, "total_sec": multi_tab_sec,
                                   "per_load_sec": round(multi_tab_sec / 9, 3)}
        except Exception as exc:  # noqa: BLE001
            result["multi_tab"] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}

        usage = engine.get_resource_usage()
        result["peak_rss_mb"] = round(peak_rss, 2)
        result["cpu_seconds_end"] = usage.get("cpu_seconds", 0.0)
        result["cpu_seconds_used"] = round(result["cpu_seconds_end"] - result["cpu_seconds_start"], 3)
        pid = usage.get("pid")
        shutdown = engine.shutdown()
        engine = None
        result["shutdown"] = shutdown
        orphan = False
        if pid:
            try:
                import psutil

                orphan = psutil.pid_exists(pid)
            except Exception:
                orphan = False
        result["orphan_after_shutdown"] = orphan
        passed = sum(1 for v in result["workloads"].values() if v["passed"])
        result["workloads_passed"] = passed
        result["workloads_total"] = len(WORKLOADS)
        result["score_pct"] = round(100.0 * passed / len(WORKLOADS), 1)
    except FileNotFoundError as exc:
        result["status"] = "not_installed"
        result["error"] = str(exc)[:300]
    except Exception as exc:  # noqa: BLE001
        result["status"] = "error"
        result["error"] = f"{type(exc).__name__}: {str(exc)[:400]}"
    finally:
        if engine is not None:
            try:
                engine.shutdown()
            except Exception:
                pass
    return result


# ------------------------------------------------------------------------------ workers test
def _worker_load(name: str, base_url: str, shared_root: Path, worker_id: int, loads: int, out: list, allow_local: bool) -> None:
    engine = None
    t0 = time.perf_counter()
    try:
        # All workers share ONE process registry (port ownership) but have isolated profiles/logs.
        manager = BrowserProcessManager(root=shared_root)
        kwargs: dict[str, Any] = {
            "manager": manager,
            "profile_dir": shared_root / "profiles" / f"{name}-w{worker_id}",
            "log_path": shared_root / "logs" / f"{name}-w{worker_id}.log",
            "worker": f"bench-w{worker_id}",
        }
        if name in {"obscura", "moli", "lightpanda"}:
            kwargs["allow_local"] = allow_local
        engine = create_engine(name, **kwargs)
        engine.initialize()
        engine.connect()
        page = engine.new_page()
        ok = 0
        for _ in range(loads):
            engine.navigate(page, base_url + "/dynamic_hydrate.html", timeout=12.0)
            engine.wait_for_ready(page, timeout=3.0, marker="window.__HYDRATED__")
            data = engine.evaluate_javascript(page, JOB_CARDS_JS)
            if isinstance(data, dict) and len(data.get("cards") or []) == 4:
                ok += 1
        rss = engine.get_resource_usage().get("rss_mb", 0.0)
        out[worker_id] = {"ok": ok, "loads": loads, "rss_mb": rss, "elapsed_sec": round(time.perf_counter() - t0, 2)}
    except Exception as exc:  # noqa: BLE001
        out[worker_id] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}", "elapsed_sec": round(time.perf_counter() - t0, 2)}
    finally:
        if engine is not None:
            try:
                engine.shutdown()
            except Exception:
                pass


def run_workers(name: str, base_url: str, run_root: Path, *, counts: tuple[int, ...], loads: int = 4, allow_local: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for n in counts:
        results: list[Any] = [None] * n
        threads = [threading.Thread(target=_worker_load, args=(name, base_url, run_root, i, loads, results, allow_local)) for i in range(n)]
        t0 = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        wall = round(time.perf_counter() - t0, 2)
        ok = sum((r or {}).get("ok", 0) for r in results)
        rss = round(sum((r or {}).get("rss_mb", 0.0) for r in results), 1)
        errors = [r.get("error") for r in results if r and r.get("error")]
        out[f"workers_{n}"] = {
            "wall_sec": wall,
            "loads_ok": ok,
            "loads_expected": n * loads,
            "aggregate_rss_mb": rss,
            "avg_rss_per_worker_mb": round(rss / n, 1) if n else 0.0,
            "errors": errors[:2],
        }
    return out


# ------------------------------------------------------------------------------ httpx baseline
def run_httpx_baseline(base_url: str) -> dict[str, Any]:
    import httpx

    rows: dict[str, Any] = {}
    for w in WORKLOADS:
        url = base_url + w["path"].split("#", 1)[0]
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                resp = client.get(url)
            elapsed = time.perf_counter() - t0
            if w["name"] == "job_detail":
                ok = "AI Engineer" in resp.text and "application/ld+json" in resp.text
                cards = 0
            else:
                cards = len(CARD_RE.findall(resp.text))
                # static HTML only: count cards in raw HTML
                ok = cards == w.get("expect_cards", cards) and w.get("expect_cards") is not None
            rows[w["name"]] = {"passed": bool(ok), "cards_found": cards, "elapsed_sec": round(elapsed, 3),
                               "bytes": len(resp.content)}
        except Exception as exc:  # noqa: BLE001
            rows[w["name"]] = {"passed": False, "error": str(exc)[:160]}
    passed = sum(1 for v in rows.values() if v.get("passed"))
    return {"engine": "httpx", "status": "ok", "workloads": rows, "workloads_passed": passed,
            "workloads_total": len(WORKLOADS), "score_pct": round(100.0 * passed / len(WORKLOADS), 1),
            "note": "browserless HTTP baseline: cannot execute JavaScript, so dynamic fixtures are expected to fail"}


# -------------------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "engine_bench.json"))
    ap.add_argument("--engines", default=",".join(ENGINE_NAMES))
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--skip-workers", action="store_true")
    args = ap.parse_args()

    run_root = Path(os.environ.get("MK_ENGINE_RUN_ROOT") or (Path.home() / ".mk-autoapply-eval" / "run" / "bench"))
    run_root = run_root / time.strftime("%Y%m%d-%H%M%S")
    run_root.mkdir(parents=True, exist_ok=True)
    srv, base_url = start_fixture_server()
    names = [n.strip() for n in args.engines.split(",") if n.strip()]
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {"platform": sys.platform, "python": sys.version.split()[0], "fixtures": len(WORKLOADS)},
        "base_url": base_url,
        "repeats": args.repeats,
        "engines": {},
    }
    try:
        report["engines"]["httpx"] = run_httpx_baseline(base_url)
        print("httpx:", report["engines"]["httpx"]["workloads_passed"], "/", len(WORKLOADS))
        for name in names:
            print(f"running {name} ...", flush=True)
            res = run_single_engine(name, base_url, repeats=args.repeats, run_root=run_root, allow_local=True)
            if res.get("status") == "ok" and not args.skip_workers:
                counts = (3,) if name == "chrome_headless" else (1, 2, 4)
                res["workers"] = run_workers(name, base_url, run_root, counts=counts, loads=4, allow_local=True)
            report["engines"][name] = res
            print(f"  {name}: status={res.get('status')} passed={res.get('workloads_passed')}/{res.get('workloads_total')} "
                  f"idle={res.get('idle_rss_mb')}MB peak={res.get('peak_rss_mb')}MB "
                  f"launch={res.get('launch_sec')}s orphan={res.get('orphan_after_shutdown')}")
            for wn, wv in (res.get("workloads") or {}).items():
                if not wv.get("passed"):
                    print(f"    FAIL {wn}: {wv.get('problems')} {wv.get('errors')}")
        # orphan inspection across the eval dir
        mgr = BrowserProcessManager()
        report["orphans_after_run"] = mgr.find_orphans()
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
