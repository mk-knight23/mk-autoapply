"""P6 final validation harness for the headless-engine / discovery / application-intelligence work.

Runs and records real checks (no fabricated results):

  * unit_full            — full ``unittest discover -s tests`` suite
  * integration_modules  — targeted P1–P5 modules re-run
  * isolation            — candidate-isolation / ownership / non-owner safety suites
  * load                  — lightweight engine workers in parallel on local fixtures
  * soak                  — repeated navigate/page-create-destroy cycles on real engines,
                            checking extraction correctness, bounded RSS growth and cleanup
  * failure_recovery      — SIGKILL a running engine, confirm crash detection + registry prune,
                            then confirm a fresh engine serves the fixture again
  * version_parity        — ``version_sync.py --check``
  * docs                  — required deliverables present
  * privacy               — ``privacy_audit.py`` summary + PII scan of new docs/artifacts

Usage:
    .venv/bin/python scripts/ops/final_validation.py --soak-seconds 30 \
        --out docs/bench/final_validation.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.automation.engines.base import JOB_CARDS_JS  # noqa: E402
from core.automation.engines.process_manager import (  # noqa: E402
    BrowserProcessManager,
    resolve_engine_binary,
)

ENGINE_FIXTURES = ROOT_DIR / "tests" / "fixtures" / "engines"

INTEGRATION_MODULES = [
    "tests.test_browser_engines",
    "tests.test_discovery_routing",
    "tests.test_semantic_fill_assist",
    "tests.test_verification_ledger_wiring",
    "tests.test_parallel_hygiene",
    "tests.test_browser_intel_data",
]

ISOLATION_MODULES = [
    "tests.test_candidate_isolation_matrix",
    "tests.test_browser_ownership_fail_closed",
    "tests.test_non_owner_submission_safety",
    "tests.test_portal_batch_isolation",
]

EXPECTED_DOCS = [
    "docs/BROWSER-ENGINES.md",
    "docs/HEADLESS-ENGINE-BENCHMARKS.md",
    "docs/DISCOVERY-PROVIDERS.md",
    "docs/SEMANTIC-FORMS.md",
    "docs/APPLICATION-VERIFICATION.md",
    "docs/RESOURCE-GOVERNOR.md",
    "docs/DASHBOARD-BROWSER-INTEL.md",
    "docs/COMPLETION-REPORT-2026-12-24.md",
    "docs/bench/engine_bench.json",
    "docs/bench/discovery_bench_p2.json",
]

_SUMMARY_RE = re.compile(r"^Ran (\d+) tests? in .*$", re.M)
_SKIP_RE = re.compile(r"skipped=(\d+)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SAFE_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "test.com", "localhost")


def parse_unittest_summary(text: str) -> dict:
    """Parse unittest stderr summary into {ran, skipped, status}."""
    ran = None
    m = _SUMMARY_RE.search(text or "")
    if m:
        ran = int(m.group(1))
    status = "unknown"
    if re.search(r"^OK\b", text or "", re.M):
        status = "OK"
    elif re.search(r"^FAILED\b", text or "", re.M):
        status = "FAILED"
    skip_m = re.findall(r"skipped=(\d+)", text or "")
    skipped = int(skip_m[-1]) if skip_m else 0
    return {"ran": ran, "skipped": skipped, "status": status}


def scan_texts_for_emails(texts: list[str]) -> list[str]:
    """Return non-example e-mail addresses found in the given texts (PII sweep helper)."""
    found: list[str] = []
    for text in texts:
        for match in _EMAIL_RE.findall(text or ""):
            domain = match.split("@", 1)[-1].lower()
            if any(domain == d or domain.endswith("." + d) for d in _SAFE_EMAIL_DOMAINS):
                continue
            if match not in found:
                found.append(match)
    return found


def run_unittest(modules: list[str] | None = None, *, timeout: int = 900) -> dict:
    if modules:
        cmd = [sys.executable, "-m", "unittest", *modules]
    else:
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT_DIR), capture_output=True, text=True, timeout=timeout)
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        parsed = parse_unittest_summary(out)
        return {
            "ok": proc.returncode == 0 and parsed["status"] == "OK",
            "returncode": proc.returncode,
            "seconds": round(time.time() - t0, 1),
            **parsed,
            "tail": out.strip().splitlines()[-4:] if out.strip() else [],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": None, "seconds": round(time.time() - t0, 1),
                "ran": None, "skipped": 0, "status": "TIMEOUT", "tail": []}


def _fixture_server():
    from scripts.ops.bench_engines import start_fixture_server

    return start_fixture_server()


def run_load(base_url: str, *, workers: int = 4, loads: int = 8) -> dict:
    from scripts.ops.bench_engines import run_workers

    out: dict = {"workers": workers, "loads_per_worker": loads, "engines": {}}
    with tempfile.TemporaryDirectory() as tmp:
        run_root = Path(tmp)
        for name in ("lightpanda", "moli"):
            if resolve_engine_binary(name) is None:
                out["engines"][name] = {"skipped": "binary_not_installed"}
                continue
            res = run_workers(name, base_url, run_root / name, counts=(workers,), loads=loads, allow_local=True)
            row = res.get(f"workers_{workers}") or {}
            ok = (row.get("loads_ok") == workers * loads and not row.get("errors"))
            out["engines"][name] = {
                "ok": bool(ok),
                "wallSec": row.get("wall_sec"),
                "loadsOk": row.get("loads_ok"),
                "loadsExpected": row.get("loads_expected"),
                "aggregateRssMb": row.get("aggregate_rss_mb"),
                "avgRssPerWorkerMb": row.get("avg_rss_per_worker_mb"),
                "errors": (row.get("errors") or [])[:2],
            }
    hard = [v for v in out["engines"].values() if "skipped" not in v]
    out["ok"] = bool(hard) and all(v["ok"] for v in hard)
    return out


def run_soak(engine_name: str, base_url: str, *, seconds: float = 30.0) -> dict:
    from core.automation.engines import create_engine
    import psutil

    result: dict = {"engine": engine_name, "target_seconds": seconds}
    with tempfile.TemporaryDirectory() as tmp:
        run_root = Path(tmp)
        manager = BrowserProcessManager(root=run_root)
        kwargs = {"manager": manager, "profile_dir": run_root / "profile", "log_path": run_root / "engine.log",
                  "allow_local": True}
        from core.automation.engines.cdp_engine import CdpBrowserEngine

        engine = create_engine(engine_name, **kwargs)
        if not isinstance(engine, CdpBrowserEngine):
            raise ValueError("soak requires a managed CDP engine")
        pid = 0
        try:
            engine.initialize()
            engine.connect()
            pid = engine.managed.pid if engine.managed else 0
            page = engine.new_page()
            t0 = time.time()
            iterations = 0
            failures = 0
            samples: list[float] = []
            baseline_rss = float(engine.get_resource_usage().get("rss_mb", 0.0))
            url = base_url + "/dynamic_hydrate.html"
            while time.time() - t0 < seconds:
                try:
                    engine.navigate(page, url, timeout=12.0)
                    engine.wait_for_ready(page, timeout=4.0, marker="window.__HYDRATED__")
                    data = engine.evaluate_javascript(page, JOB_CARDS_JS) or {}
                    if len(data.get("cards") or []) != 4:
                        failures += 1
                    if iterations % 5 == 4:
                        engine.close_page(page)
                        page = engine.new_page()
                except Exception:  # noqa: BLE001 - counted as soak failure
                    failures += 1
                iterations += 1
                if iterations % 10 == 0:
                    samples.append(round(float(engine.get_resource_usage().get("rss_mb", 0.0)), 1))
            final_rss = float(engine.get_resource_usage().get("rss_mb", 0.0))
            peak_rss = max(samples + [baseline_rss, final_rss])
            growth = round(final_rss - baseline_rss, 2)
            bounded = growth <= max(20.0, baseline_rss * 0.5)
            elapsed = round(time.time() - t0, 1)
        except Exception as exc:  # noqa: BLE001
            return {"engine": engine_name, "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        finally:
            shutdown = {}
            try:
                shutdown = engine.shutdown()
            except Exception as exc:  # noqa: BLE001
                shutdown = {"error": str(exc)[:120]}
        if engine._proc is not None:
            try:
                engine._proc.wait(timeout=2.0)
            except Exception:
                pass
        orphan = bool(pid and psutil.pid_exists(pid))
        proc = (shutdown or {}).get("process") or {}
        result.update({
            "ok": bool(failures == 0 and not orphan and not proc.get("survived", False) and bounded),
            "iterations": iterations,
            "failures": failures,
            "elapsedSec": elapsed,
            "baselineRssMb": round(baseline_rss, 2),
            "finalRssMb": round(final_rss, 2),
            "peakRssMb": round(peak_rss, 2),
            "growthMb": growth,
            "growthBounded": bounded,
            "shutdown": {k: proc.get(k) for k in ("graceful", "killed", "survived")},
            "orphanAfterShutdown": orphan,
            "rssSamplesMb": samples[:12],
        })
    return result


def run_failure_recovery(base_url: str) -> dict:
    """SIGKILL a running engine; assert crash detection, registry prune, and clean restart."""
    from core.automation.engines import create_engine
    import psutil

    out: dict = {}
    with tempfile.TemporaryDirectory() as tmp:
        run_root = Path(tmp)
        manager = BrowserProcessManager(root=run_root)
        kwargs = {"manager": manager, "profile_dir": run_root / "profile", "log_path": run_root / "engine.log",
                  "allow_local": True}
        from core.automation.engines.cdp_engine import CdpBrowserEngine

        engine = create_engine("lightpanda", **kwargs)
        if not isinstance(engine, CdpBrowserEngine):
            raise ValueError("crash recovery requires a managed CDP engine")
        try:
            engine.initialize()
            engine.connect()
            pid = engine.managed.pid if engine.managed else 0
            proc = engine._proc
            if pid <= 1 or proc is None or proc.pid != pid or proc.poll() is not None:
                raise RuntimeError("no verified live child for crash recovery")
            proc.kill()
            try:
                if engine._proc is not None:
                    engine._proc.wait(timeout=3.0)
            except Exception:
                pass
            detected = False
            try:
                page = engine.new_page()
                engine.evaluate_javascript(page, "1+1")
            except Exception:  # noqa: BLE001 - crash must surface as an error, not a silent success
                detected = True
            shutdown = engine.shutdown()
            live_after = manager.list_processes()
            out["crashDetected"] = detected
            out["shutdownSurvived"] = bool((shutdown.get("process") or {}).get("survived", False))
            out["registryPruned"] = len(live_after) == 0
            out["deadPidGone"] = not psutil.pid_exists(pid)
        finally:
            try:
                engine.shutdown()
            except Exception:
                pass
        # Recovery: a fresh engine must serve the fixture again with the same manager/registry.
        engine2 = create_engine("lightpanda", **kwargs)
        try:
            engine2.initialize()
            engine2.connect()
            page = engine2.new_page()
            engine2.navigate(page, base_url + "/static_board.html", timeout=12.0)
            engine2.wait_for_ready(page, timeout=3.0)
            cards = len((engine2.evaluate_javascript(page, JOB_CARDS_JS) or {}).get("cards") or [])
            out["recoveredCards"] = cards
            out["ok"] = bool(out.get("crashDetected") and out.get("registryPruned") and cards == 6)
        finally:
            try:
                engine2.shutdown()
            except Exception:
                pass
    return out


def run_version_check() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "ops" / "version_sync.py"), "--check"],
        cwd=str(ROOT_DIR), capture_output=True, text=True, timeout=60,
    )
    return {"ok": proc.returncode == 0, "output": (proc.stdout or proc.stderr or "").strip()[:300]}


def run_docs_check() -> dict:
    missing = [d for d in EXPECTED_DOCS if not (ROOT_DIR / d).is_file()]
    return {"ok": not missing, "expected": len(EXPECTED_DOCS), "missing": missing}


def run_privacy_check() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "ops" / "privacy_audit.py"), "--repo", str(ROOT_DIR), "--json"],
        cwd=str(ROOT_DIR), capture_output=True, text=True, timeout=120,
    )
    summary: dict = {"returncode": proc.returncode}
    try:
        payload = json.loads(proc.stdout or "{}")
        repos = payload.get("repos") or []
        summary["repos"] = [
            {
                "trackedSensitive": len(r.get("tracked_sensitive") or []),
                "historySensitive": int(r.get("history_sensitive_count") or 0),
                "publicRemote": bool(r.get("public_remote")),
                "exposed": bool(r.get("exposed")),
            }
            for r in repos
        ]
    except Exception:  # noqa: BLE001
        summary["parseError"] = True
    texts: list[str] = []
    for rel in EXPECTED_DOCS + ["CHANGELOG.md", "docs/HEADLESS-ENGINE-BENCHMARKS.md"]:
        p = ROOT_DIR / rel
        if p.is_file() and p.suffix in (".md", ".json"):
            try:
                texts.append(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
    summary["docEmails"] = scan_texts_for_emails(texts)
    summary["ok"] = not summary["docEmails"] and not any(r["exposed"] for r in summary.get("repos", []))
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P6 final validation harness")
    ap.add_argument("--soak-seconds", type=float, default=30.0)
    ap.add_argument("--skip-soak", action="store_true")
    ap.add_argument("--skip-full-unit", action="store_true")
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "final_validation.json"))
    args = ap.parse_args(argv)

    report: dict = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "python": sys.version.split()[0],
                    "host": sys.platform, "checks": {}}
    checks = report["checks"]
    print("[final-validation] unit_full ...", flush=True)
    checks["unit_full"] = ({"skipped_by_flag": True} if args.skip_full_unit else run_unittest())
    print("[final-validation] integration modules ...", flush=True)
    checks["integration"] = run_unittest(INTEGRATION_MODULES)
    print("[final-validation] isolation suites ...", flush=True)
    checks["isolation"] = run_unittest(ISOLATION_MODULES)
    print("[final-validation] version/docs ...", flush=True)
    checks["version_parity"] = run_version_check()
    checks["docs"] = run_docs_check()

    srv, base_url = _fixture_server()
    try:
        print("[final-validation] load ...", flush=True)
        checks["load"] = run_load(base_url)
        if not args.skip_soak:
            checks["soak"] = {}
            for name in ("lightpanda", "moli"):
                if resolve_engine_binary(name) is None:
                    checks["soak"][name] = {"skipped": "binary_not_installed"}
                    continue
                print(f"[final-validation] soak {name} {args.soak_seconds}s ...", flush=True)
                checks["soak"][name] = run_soak(name, base_url, seconds=args.soak_seconds)
            soak_rows = [v for v in checks["soak"].values() if "skipped" not in v]
            checks["soak_ok"] = bool(soak_rows) and all(v.get("ok") for v in soak_rows)
        else:
            checks["soak_ok"] = True
        if resolve_engine_binary("lightpanda") is not None:
            print("[final-validation] failure recovery ...", flush=True)
            checks["failure_recovery"] = run_failure_recovery(base_url)
        else:
            checks["failure_recovery"] = {"skipped": "binary_not_installed"}
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass

    print("[final-validation] privacy ...", flush=True)
    checks["privacy"] = run_privacy_check()

    hard_ok = [
        checks["unit_full"].get("ok", True),
        checks["integration"].get("ok", False),
        checks["isolation"].get("ok", False),
        checks["version_parity"].get("ok", False),
        checks["docs"].get("ok", False),
        checks["load"].get("ok", False),
        checks["soak_ok"],
        checks.get("failure_recovery", {}).get("ok", True),
        checks["privacy"].get("ok", False),
    ]
    report["ok"] = all(bool(x) for x in hard_ok)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[final-validation] ok={report['ok']} -> {out_path}")
    for key, val in checks.items():
        if isinstance(val, dict) and "ok" in val:
            print(f"  {key:16s} ok={val['ok']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
