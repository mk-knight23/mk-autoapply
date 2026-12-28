"""Bounded resource/tab-leak soak (synthetic + read-only, no campaign activity).

Part 1 — tab-registry soak: many admit → register → release cycles against a temporary
         TabManager (fake pages), asserting open tabs return to zero and the registry stays
         bounded (no leaked records, no unbounded growth).
Part 2 — engine soak: repeated launch → navigate → extract → teardown cycles of the qualified
         lightweight engine against a local fixture; measures per-cycle RSS, process orphans
         and teardown time.

Writes ``docs/bench/soak_tabs.json``. Not a load test of any third-party platform.

    .venv/bin/python scripts/ops/soak_tabs.py --cycles 20 --registry-cycles 200
"""

from __future__ import annotations

import argparse
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

FIXTURES = ROOT_DIR / "tests" / "fixtures" / "engines"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].lstrip("/") or "dynamic_hydrate.html"
        target = (FIXTURES / path).resolve()
        if not str(target).startswith(str(FIXTURES.resolve())) or not target.is_file():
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


class _FakePage:
    def __init__(self, url: str) -> None:
        self.url = url
        self.name = ""
        self._closed = False

    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        self._closed = True

    def evaluate(self, script, arg=None):
        if "window.name = v" in str(script):
            self.name = str(arg or "")
        elif "return window.name" in str(script):
            return self.name
        return None


def registry_soak(cycles: int, root: Path) -> dict:
    from core.browser.tab_manager import TabLimits, TabManager, TabState

    mgr = TabManager(root, candidate="MK-0001", port=9222, limits=TabLimits())
    open_after_cycle: list[int] = []
    total_records: list[int] = []
    started = time.perf_counter()
    errors: list[str] = []
    for i in range(cycles):
        try:
            allowed, token, reason = mgr.reserve_tab("application")
            if not allowed:
                # reclaim what policy allows, then retry once (same as get_context)
                mgr.close_completed_tabs()
                mgr.close_abandoned_tabs()
                allowed, token, reason = mgr.reserve_tab("application")
            if not allowed:
                errors.append(f"cycle {i}: reservation refused ({reason})")
                continue
            page = _FakePage(url=f"https://boards.greenhouse.io/acme/jobs/{i}")
            tid = mgr.register_tab(page, kind="application", platform="greenhouse",
                                   job_id=f"J{i}", reservation=token, origin="soak")
            mgr.release_tab(tid, state="COMPLETED" if i % 3 else "IDLE", close=True, page=page)
            # reuse may keep one warm tab; close it as a worker shutdown would
            mgr.close_completed_tabs()
            for rec in mgr.list_tabs():
                if rec["state"] in {TabState.IDLE.value, TabState.COMPLETED.value}:
                    mgr.close_tab(rec["tab_id"], reason="soak_close")
            state = mgr._load()
            live = [r for r in (state.get("tabs") or {}).values() if r.get("state") != "CLOSED"]
            open_after_cycle.append(len(live))
            total_records.append(len(state.get("tabs") or {}))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"cycle {i}: {type(exc).__name__}: {exc}")
    elapsed = time.perf_counter() - started
    return {
        "cycles": cycles,
        "elapsed_sec": round(elapsed, 3),
        "avg_cycle_ms": round(elapsed * 1000.0 / max(1, cycles), 2),
        "max_open_tabs_after_cycle": max(open_after_cycle or [0]),
        "final_open_tabs": open_after_cycle[-1] if open_after_cycle else 0,
        "total_records_first": total_records[0] if total_records else 0,
        "total_records_last": total_records[-1] if total_records else 0,
        "errors": errors[:5],
        "ok": not errors and (open_after_cycle and open_after_cycle[-1] == 0 and max(open_after_cycle) <= 2),
    }


def engine_soak(engine_name: str, cycles: int, url: str, run_root: Path) -> dict:
    from core.automation.engines import create_engine

    try:
        import psutil
    except Exception:  # pragma: no cover
        psutil = None  # type: ignore[assignment]

    me = psutil.Process() if psutil else None
    rss_samples: list[float] = []
    cycle_ms: list[float] = []
    errors: list[str] = []
    orphans = 0
    for i in range(cycles):
        engine = None
        t0 = time.perf_counter()
        try:
            engine = create_engine(engine_name, run_root=run_root, profile_dir=run_root / "profiles" / engine_name)
            engine.initialize()
            engine.connect()
            page = engine.new_page()
            engine.navigate(page, url, timeout=15.0)
            try:
                engine.wait_for_ready(page, timeout=5.0, marker="window.__HYDRATED__")
            except Exception:
                pass
            data = engine.evaluate_javascript(page, "(() => document.querySelectorAll('.job-card').length)()")
            if not isinstance(data, int) or data < 1:
                errors.append(f"cycle {i}: no cards ({data!r})")
            usage = engine.get_resource_usage()
            rss_samples.append(float(usage.get("rss_mb") or 0.0))
            pid = usage.get("pid") or 0
            engine.shutdown()
            if psutil and pid:
                try:
                    if psutil.pid_exists(int(pid)):
                        if psutil.Process(int(pid)).status() != psutil.STATUS_ZOMBIE:
                            orphans += 1
                except Exception:
                    pass
            engine = None
        except Exception as exc:  # noqa: BLE001
            errors.append(f"cycle {i}: {type(exc).__name__}: {str(exc)[:120]}")
        finally:
            if engine is not None:
                try:
                    engine.shutdown()
                except Exception:
                    pass
        cycle_ms.append((time.perf_counter() - t0) * 1000.0)
    child_rss_after = 0.0
    if me is not None:
        try:
            time.sleep(0.5)
            child_rss_after = round(sum((c.memory_info().rss for c in me.children(recursive=True))) / (1024 * 1024), 2)
        except Exception:
            pass
    return {
        "engine": engine_name,
        "cycles": cycles,
        "errors": errors[:5],
        "orphans": orphans,
        "children_rss_after_mb": child_rss_after,
        "rss_first_mb": round(rss_samples[0], 2) if rss_samples else None,
        "rss_last_mb": round(rss_samples[-1], 2) if rss_samples else None,
        "rss_max_mb": round(max(rss_samples), 2) if rss_samples else None,
        "avg_cycle_ms": round(sum(cycle_ms) / max(1, len(cycle_ms)), 1),
        "ok": not errors and orphans == 0 and not (child_rss_after > 5.0),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="lightpanda")
    ap.add_argument("--cycles", type=int, default=20)
    ap.add_argument("--registry-cycles", type=int, default=200)
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "soak_tabs.json"))
    args = ap.parse_args()

    from core.automation.engines.process_manager import resolve_engine_binary

    report: dict = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host_load_1m": None,
        "registry": None,
        "engine": None,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="mk_soak_reg_") as tmp:
            report["registry"] = registry_soak(args.registry_cycles, Path(tmp))
    except Exception as exc:  # noqa: BLE001
        report["registry"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    if resolve_engine_binary(args.engine) is None:
        report["engine"] = {"ok": False, "skipped": "engine_not_installed"}
    else:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/dynamic_hydrate.html"
            with tempfile.TemporaryDirectory(prefix="mk_soak_eng_") as tmp:
                report["engine"] = engine_soak(args.engine, args.cycles, url, Path(tmp))
        finally:
            srv.shutdown()
            srv.server_close()

    try:
        report["host_load_1m"] = round(float(Path("/proc/loadavg").read_text().split()[0]), 2) if Path("/proc/loadavg").is_file() else None
    except Exception:
        pass

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if (report["registry"] or {}).get("ok") and (report["engine"] or {}).get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
