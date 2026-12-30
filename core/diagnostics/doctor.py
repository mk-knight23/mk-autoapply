"""Read-only health diagnostics (``mk doctor``).

Design rules adopted from Agent Reach's diagnostic lessons:
  * read-only by default — no repair, no config writes;
  * every check has a strict timeout and failures are isolated (one broken check never stops
    the rest);
  * structured JSON output, secrets/PII redacted;
  * actionable detail strings for each non-ok status.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

REDACT_KEYS = frozenset({
    "password", "passwd", "token", "api_key", "apikey", "secret", "cookie", "cookies",
    "authorization", "session", "email", "answers", "profile", "resume_text", "otp", "code",
})
_EMAIL_RE = None  # set lazily


@dataclass
class CheckResult:
    name: str
    status: str  # ok | warn | fail | skipped
    detail: str = ""
    duration_ms: float = 0.0
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def redact(value: Any) -> Any:
    """Recursively redact secret-like keys and email addresses before output."""
    global _EMAIL_RE
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in REDACT_KEYS:
                out[str(k)] = "[redacted]"
            else:
                out[str(k)] = redact(v)
        return out
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        if _EMAIL_RE is None:
            import re

            _EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        return _EMAIL_RE.sub("[redacted-email]", value)
    return value


def run_checks(
    checks: dict[str, Callable[[], CheckResult]],
    *,
    timeout_sec: float = 6.0,
    only: list[str] | None = None,
) -> list[CheckResult]:
    """Run checks with per-check timeout; never raises, always returns a result per check."""
    names = [n for n in checks if not only or n in only]
    results: list[CheckResult] = []
    for name in names:
        fn = checks[name]
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["result"] = fn()
            except Exception as exc:  # noqa: BLE001 - isolate check failures
                box["error"] = exc

        t0 = time.monotonic()
        thread = threading.Thread(target=target, name=f"doctor-{name}", daemon=True)
        thread.start()
        thread.join(timeout_sec)
        elapsed = (time.monotonic() - t0) * 1000.0
        if thread.is_alive():
            results.append(CheckResult(name, "fail", f"timeout after {timeout_sec:.1f}s", elapsed, {}))
            continue
        if "error" in box:
            results.append(CheckResult(name, "fail", f"{type(box['error']).__name__}: {box['error']}"[:300], elapsed, {}))
            continue
        result = box.get("result")
        if isinstance(result, CheckResult):
            result.duration_ms = round(elapsed, 1)
            result.data = redact(result.data)
            results.append(result)
        else:
            results.append(CheckResult(name, "warn", "check returned no result", elapsed, {}))
    return results


# ------------------------------------------------------------------ built-in checks

_BUILTIN_CHECKS: dict[str, Callable[..., CheckResult]] = {}


def check(name: str):
    def deco(fn: Callable[..., CheckResult]):
        _BUILTIN_CHECKS[name] = fn
        return fn

    return deco


@check("version")
def check_version() -> CheckResult:
    root = Path(__file__).resolve().parents[2]
    raw = (root / "VERSION").read_text(encoding="utf-8").strip() if (root / "VERSION").is_file() else ""
    return CheckResult("version", "ok" if raw else "warn", raw or "VERSION file missing", data={"version": raw})


@check("python")
def check_python() -> CheckResult:
    import platform
    import sys

    ok = sys.version_info >= (3, 12)
    return CheckResult("python", "ok" if ok else "warn", platform.python_version(), data={"executable": sys.executable})


@check("dependencies")
def check_dependencies() -> CheckResult:
    import importlib.metadata

    wanted = ("playwright", "httpx", "psutil", "scrapling", "crawl4ai", "selenium", "PyYAML", "requests")
    versions: dict[str, str | None] = {}
    for name in wanted:
        try:
            versions[name] = importlib.metadata.version(name)
        except Exception:
            versions[name] = None
    core_missing = [n for n in ("playwright", "PyYAML") if not versions.get(n)]
    status = "fail" if core_missing else "ok"
    return CheckResult("dependencies", status, f"missing core: {core_missing}" if core_missing else "core deps present",
                       data={"versions": versions})


@check("cdp")
def check_cdp() -> CheckResult:
    from core.automation.registry import probe_playwright_cdp

    ports: dict[str, str] = {}
    up = 0
    for port in (9222, 9223, 9224):
        ok, reason = probe_playwright_cdp(port=port, timeout=0.4)
        ports[str(port)] = reason
        up += 1 if ok else 0
    status = "ok" if up else "warn"
    return CheckResult("cdp", status, f"{up}/3 candidate CDP ports up", data={"ports": ports})


@check("candidates")
def check_candidates() -> CheckResult:
    from core.candidates.storage import CandidateRegistry, default_data_dir

    repo_root = Path(__file__).resolve().parents[2]
    data_root = default_data_dir(repo_root)
    if not (data_root / "registry.sqlite").is_file():
        return CheckResult("candidates", "skipped", f"no registry at {data_root}")
    reg = CandidateRegistry(data_dir=data_root, repo_root=repo_root, create=False)
    rows = []
    for rec in reg.list_candidates(include_archived=True):
        cid = rec["candidate_id"]
        ctx = reg.get_context(cid)
        rows.append({
            "candidate_id": cid,
            "status": rec.get("status"),
            "stop_file": bool(ctx.stop_file.exists()),
            "browser_data": bool(Path(getattr(ctx, "browser_data_dir", "") or "").exists()) if hasattr(ctx, "browser_data_dir") else None,
        })
    status = "ok" if rows else "warn"
    return CheckResult("candidates", status, f"{len(rows)} candidate(s)", data={"candidates": rows})


@check("shared_catalog")
def check_shared_catalog() -> CheckResult:
    import sqlite3
    from core.candidates.storage import default_data_dir

    db = default_data_dir(Path(__file__).resolve().parents[2]) / "registry.sqlite"
    if not db.is_file():
        return CheckResult("shared_catalog", "skipped", "registry.sqlite missing")
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            total = conn.execute("SELECT COUNT(*) FROM shared_jobs").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM shared_jobs WHERE expired = 0").fetchone()[0]
    except sqlite3.Error as exc:
        return CheckResult("shared_catalog", "fail", f"sqlite_error: {exc}")
    return CheckResult("shared_catalog", "ok", f"{active} active / {total} total shared jobs",
                       data={"active": active, "total": total})


@check("resource_governor")
def check_resource_governor() -> CheckResult:
    from core.orchestration.resources import ResourceGovernor, collect_snapshot

    snap = collect_snapshot()
    gov = ResourceGovernor()
    mode = gov.sample(collector=lambda: snap, force=True, record_history=False)
    status = "ok" if mode in ("green", "yellow") else "warn"
    return CheckResult("resource_governor", status, f"mode={mode}",
                       data={"mode": mode, "snapshot": snap.to_dict()})


@check("task_queue")
def check_task_queue() -> CheckResult:
    from core.orchestration.task_queue import TaskQueue

    db = Path.home() / ".mk-autoapply-live" / "logs" / "orchestrator" / "tasks.sqlite"
    if not db.is_file():
        return CheckResult("task_queue", "skipped", "no tasks.sqlite (queue not initialised in live root)")
    stats = TaskQueue(db).stats()
    return CheckResult("task_queue", "ok", f"{stats.get('total', 0)} task(s)", data=stats)


@check("discovery_providers")
def check_discovery_providers() -> CheckResult:
    from core.discovery.providers.registry import ProviderRegistry

    rows = ProviderRegistry().describe_all()
    avail = [r["name"] for r in rows if r.get("available")]
    return CheckResult("discovery_providers", "ok" if avail else "fail",
                       f"{len(avail)}/{len(rows)} available: {', '.join(avail)}", data={"providers": rows})


@check("automation_engines")
def check_automation_engines() -> CheckResult:
    from core.automation.registry import BENCHMARK_REQUIRED_ENGINES, EngineRegistry

    rows = EngineRegistry().describe_all()
    avail = [r["name"] for r in rows if r.get("available")]
    installed_only = [
        f"{r['name']}({r.get('reason', '')})"
        for r in rows
        if r.get("installed") and not r.get("available") and r["name"] in BENCHMARK_REQUIRED_ENGINES
    ]
    detail = f"{len(avail)}/{len(rows)} available: {', '.join(avail)}"
    if installed_only:
        detail += f"; installed, not routed: {', '.join(installed_only)}"
    return CheckResult("automation_engines", "ok" if avail else "fail", detail, data={"engines": rows})


@check("maintenance")
def check_maintenance() -> CheckResult:
    live = Path.home() / ".mk-autoapply-live" / "logs" / "maintenance"
    if not live.is_dir():
        return CheckResult("maintenance", "skipped", "no maintenance directory yet")
    reports = sorted(live.glob("maintenance-*.json"))
    if not reports:
        return CheckResult("maintenance", "warn", "no maintenance report found")
    age_h = (time.time() - reports[-1].stat().st_mtime) / 3600.0
    status = "ok" if age_h <= 26 else "warn"
    return CheckResult("maintenance", status, f"latest report {reports[-1].name} ({age_h:.1f}h old)",
                       data={"latest": reports[-1].name, "age_hours": round(age_h, 1)})


@check("git_state")
def check_git_state() -> CheckResult:
    root = Path(__file__).resolve().parents[2]
    try:
        proc = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True, timeout=5)
    except Exception as exc:  # noqa: BLE001
        return CheckResult("git_state", "warn", f"git unavailable: {exc}")
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        head = ""
    return CheckResult("git_state", "ok", f"HEAD {head}, {len(lines)} modified path(s)",
                       data={"head": head, "modified_count": len(lines)})


def builtin_checks() -> dict[str, Callable[[], CheckResult]]:
    return dict(_BUILTIN_CHECKS)


def run_doctor(*, only: list[str] | None = None, timeout_sec: float = 6.0) -> dict[str, Any]:
    checks = builtin_checks()
    results = run_checks(checks, timeout_sec=timeout_sec, only=only)
    summary = {"ok": 0, "warn": 0, "fail": 0, "skipped": 0}
    for r in results:
        summary[r.status] = summary.get(r.status, 0) + 1
    return {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "read_only": True,
        "summary": summary,
        "checks": [r.to_dict() for r in results],
    }
