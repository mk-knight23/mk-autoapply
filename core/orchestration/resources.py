"""Adaptive resource governor for the parallel campaign supervisor.

The governor watches host memory pressure, load average and the RSS of MK AutoApply
processes, then maps the reading to one of five operating modes:

    green      run at the configured concurrency
    yellow     reduce discovery concurrency, keep apply slots
    orange     stop admitting new browser workers; let in-flight work finish
    red        stop admitting work (drain); do not interrupt a final submission
    recovery   gradually return to green after a sustained quiet period

It is intentionally dependency-free (stdlib + macOS/Linux system commands) so the
running supervisor can use it on any local workstation without adding psutil.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MODES = ("green", "yellow", "orange", "red", "recovery")


@dataclass
class ResourceThresholds:
    """Configurable thresholds; defaults target a 16 GB Mac with a 6–8 GB automation budget."""

    poll_interval_sec: float = 15.0
    available_memory_warn_pct: float = 20.0
    available_memory_low_pct: float = 10.0
    available_memory_critical_pct: float = 5.0
    load_per_core_warn: float = 1.5
    load_per_core_critical: float = 2.5
    automation_memory_soft_mb: float = 6000.0
    automation_memory_hard_mb: float = 8000.0
    browser_memory_warning_mb: float = 2500.0
    browser_memory_critical_mb: float = 3000.0
    recovery_stable_samples: int = 3

    @classmethod
    def from_execution(cls, execution: Any) -> "ResourceThresholds":
        """Build thresholds from an ExecutionConfig-like object."""

        def _f(name: str, default: float) -> float:
            try:
                value = getattr(execution, name, default)
                return float(value if value is not None else default)
            except (TypeError, ValueError):
                return float(default)

        def _i(name: str, default: int) -> int:
            try:
                return int(getattr(execution, name, default) or default)
            except (TypeError, ValueError):
                return int(default)

        return cls(
            poll_interval_sec=max(1.0, _f("resource_poll_interval_sec", 15.0)),
            automation_memory_soft_mb=max(500.0, _f("automation_memory_soft_limit_mb", 6000.0)),
            automation_memory_hard_mb=max(1000.0, _f("automation_memory_hard_limit_mb", 8000.0)),
            recovery_stable_samples=max(1, _i("resource_recovery_stable_samples", 3)),
        )


@dataclass
class ResourceSnapshot:
    timestamp: float = 0.0
    total_memory_mb: float = 0.0
    available_memory_mb: float = 0.0
    available_memory_pct: float = 100.0
    load_1m: float = 0.0
    cpu_count: int = 1
    load_per_core: float = 0.0
    automation_rss_mb: float = 0.0
    automation_processes: int = 0
    source: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "total_memory_mb": round(self.total_memory_mb, 1),
            "available_memory_mb": round(self.available_memory_mb, 1),
            "available_memory_pct": round(self.available_memory_pct, 1),
            "load_1m": round(self.load_1m, 2),
            "cpu_count": self.cpu_count,
            "load_per_core": round(self.load_per_core, 2),
            "automation_rss_mb": round(self.automation_rss_mb, 1),
            "automation_processes": self.automation_processes,
            "source": self.source,
        }


def _run(cmd: list[str], timeout: float = 3.0) -> str:
    try:
        return subprocess.check_output(cmd, text=True, timeout=timeout, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""


def _parse_vm_stat(text: str) -> tuple[int, int]:
    """Return (page_size, available_pages) from macOS ``vm_stat``."""

    page_size = 4096
    m = re.search(r"page size of\s+(\d+)\s+bytes", text)
    if m:
        page_size = int(m.group(1))
    pages: dict[str, int] = {}
    for line in text.splitlines():
        mm = re.match(r'"?([^:"]+)"?\s*:\s*(\d+)\.?', line.strip())
        if mm:
            pages[mm.group(1).strip().lower()] = int(mm.group(2))
    # Approximate reclaimable memory on macOS: free + inactive + speculative + purgeable.
    available_pages = sum(
        pages.get(key, 0)
        for key in ("pages free", "pages inactive", "pages speculative", "pages purgeable")
    )
    return page_size, available_pages


def _memory_snapshot() -> tuple[float, float, str]:
    """Return (total_mb, available_mb, source) using stdlib + OS utilities."""

    if os.name == "posix" and os.uname().sysname == "Darwin":
        total_bytes = 0
        raw = _run(["sysctl", "-n", "hw.memsize"])
        if raw.strip().isdigit():
            total_bytes = int(raw.strip())
        page_size, available_pages = _parse_vm_stat(_run(["vm_stat"]))
        available_bytes = page_size * available_pages
        if total_bytes > 0 and available_bytes >= 0:
            return total_bytes / (1024 * 1024), available_bytes / (1024 * 1024), "macos:vm_stat"

    # Linux / generic fallback
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        vals: dict[str, float] = {}
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                try:
                    vals[parts[0].rstrip(":")] = float(parts[1]) / 1024.0  # kB -> MB
                except ValueError:
                    pass
        total = vals.get("MemTotal", 0.0)
        available = vals.get("MemAvailable", vals.get("MemFree", 0.0))
        return total, available, "linux:/proc/meminfo"

    # Last resort: assume no pressure data
    return 0.0, 0.0, "unavailable"


_AUTOMATION_MARKERS = (
    "mk-autoapply-live",
    "mk-autoapply-data",
    "mk-autoapply",
    "orchestration.supervisor",
    "scripts/run.py",
    "ats_family_worker.py",
    "portal_batch.py",
)


def _parse_ps_rss(text: str) -> tuple[float, int]:
    """Sum RSS (MB) and count processes whose command mentions MK AutoApply."""

    total_kb = 0.0
    count = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        rss_raw, cmd = parts
        try:
            rss_kb = float(rss_raw)
        except ValueError:
            continue
        low = cmd.lower()
        if any(marker in low for marker in _AUTOMATION_MARKERS):
            total_kb += rss_kb
            count += 1
    return total_kb / 1024.0, count


def collect_snapshot(ps_output: str | None = None) -> ResourceSnapshot:
    """Take a cheap point-in-time host/automation resource reading."""

    total_mb, avail_mb, source = _memory_snapshot()
    avail_pct = 100.0 if total_mb <= 0 else max(0.0, min(100.0, 100.0 * avail_mb / total_mb))
    try:
        load_1m = float(os.getloadavg()[0])
    except (OSError, TypeError):
        load_1m = 0.0
    cpu_count = max(1, os.cpu_count() or 1)
    if ps_output is None:
        ps_output = _run(["ps", "-axo", "rss=,command="], timeout=5.0)
    rss_mb, proc_count = _parse_ps_rss(ps_output or "")
    return ResourceSnapshot(
        timestamp=time.time(),
        total_memory_mb=total_mb,
        available_memory_mb=avail_mb,
        available_memory_pct=avail_pct,
        load_1m=load_1m,
        cpu_count=cpu_count,
        load_per_core=load_1m / cpu_count,
        automation_rss_mb=rss_mb,
        automation_processes=proc_count,
        source=source,
    )


def classify(snapshot: ResourceSnapshot, thresholds: ResourceThresholds) -> str:
    """Classify a raw snapshot into green / yellow / orange / red (before hysteresis)."""

    if snapshot.total_memory_mb > 0:
        if snapshot.available_memory_pct <= thresholds.available_memory_critical_pct:
            return "red"
        if snapshot.available_memory_pct <= thresholds.available_memory_low_pct:
            return "orange"
    if snapshot.automation_rss_mb >= thresholds.automation_memory_hard_mb:
        return "red"
    if snapshot.automation_rss_mb >= thresholds.automation_memory_soft_mb:
        return "orange"
    if snapshot.load_per_core >= thresholds.load_per_core_critical:
        return "orange"
    if snapshot.total_memory_mb > 0 and snapshot.available_memory_pct <= thresholds.available_memory_warn_pct:
        return "yellow"
    if snapshot.automation_rss_mb >= thresholds.automation_memory_soft_mb * 0.8:
        return "yellow"
    if snapshot.load_per_core >= thresholds.load_per_core_warn:
        return "yellow"
    return "green"


@dataclass
class ResourceGovernor:
    """Stateful classifier with hysteresis + admission limits for the supervisor."""

    thresholds: ResourceThresholds = field(default_factory=ResourceThresholds)
    state: str = "green"
    snapshot: ResourceSnapshot = field(default_factory=ResourceSnapshot)
    _stable_samples: int = 0
    _last_poll: float = 0.0
    _last_reading: str = "green"

    @classmethod
    def from_execution(cls, execution: Any) -> "ResourceGovernor":
        return cls(thresholds=ResourceThresholds.from_execution(execution))

    def effective_mode(self, snapshot: ResourceSnapshot) -> str:
        """Compute the next state from a snapshot, applying recovery hysteresis."""

        raw = classify(snapshot, self.thresholds)
        self._last_reading = raw
        if raw in ("orange", "red"):
            self._stable_samples = 0
            return raw
        if self.state in ("orange", "red"):
            # Recovering from a degraded state: hold in recovery until stable.
            if raw == "green":
                self._stable_samples += 1
                if self._stable_samples >= max(1, self.thresholds.recovery_stable_samples):
                    self._stable_samples = 0
                    return "green"
                return "recovery"
            self._stable_samples = 0
            return "recovery"
        if self.state == "recovery":
            if raw == "green":
                self._stable_samples += 1
                if self._stable_samples >= max(1, self.thresholds.recovery_stable_samples):
                    self._stable_samples = 0
                    return "green"
                return "recovery"
            self._stable_samples = 0
            return "yellow"
        if raw == "yellow":
            return "yellow"
        # green -> green
        self._stable_samples = 0
        return "green"

    def sample(
        self,
        collector: Callable[[], ResourceSnapshot] | None = None,
        *,
        force: bool = False,
        record_history: bool = True,
    ) -> str:
        """Poll if due (or forced) and return the current operating state."""

        now = time.time()
        if not force and self._last_poll and (now - self._last_poll) < self.thresholds.poll_interval_sec:
            return self.state
        self._last_poll = now
        self.snapshot = (collector or collect_snapshot)()
        self.state = self.effective_mode(self.snapshot)
        if record_history:
            append_resource_history(self.snapshot, self.state)
        return self.state

    # -------------------------------------------------------------- admission
    def allows_new_apply(self) -> bool:
        """Only green/yellow/recovery may start a new browser apply worker."""

        return self.state in ("green", "yellow", "recovery")

    def allows_new_discovery(self) -> bool:
        return self.state in ("green", "yellow", "recovery")

    def apply_limit(self, base: int) -> int:
        base = max(0, int(base))
        if self.state in ("orange", "red"):
            return 0
        if self.state == "yellow":
            return max(1, base - 1) if base >= 2 else base
        if self.state == "recovery":
            return max(1, base - 1) if base >= 3 else base
        return base

    def discovery_limit(self, base: int) -> int:
        base = max(0, int(base))
        if self.state in ("orange", "red"):
            return 0
        if self.state == "yellow":
            return max(1, base - 1) if base >= 2 else base
        if self.state == "recovery":
            return max(1, base // 2 + 1) if base >= 2 else base
        return base

    def engine_limit(self, base: int) -> int:
        """Max concurrent lightweight engine workers allowed in the current state.

        Lightweight engines are cheap (tens of MB) so they keep some capacity in orange,
        but drop to zero in red and recover gradually after a degraded state.
        """
        base = max(0, int(base))
        if self.state == "red":
            return 0
        if self.state == "orange":
            return max(0, min(2, base // 2))
        if self.state == "yellow":
            return max(1, base - 1) if base >= 2 else base
        if self.state == "recovery":
            return max(1, base // 2) if base >= 2 else base
        return base

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "last_reading": self._last_reading,
            "stable_samples": self._stable_samples,
            "thresholds": {
                "poll_interval_sec": self.thresholds.poll_interval_sec,
                "available_memory_warn_pct": self.thresholds.available_memory_warn_pct,
                "available_memory_low_pct": self.thresholds.available_memory_low_pct,
                "available_memory_critical_pct": self.thresholds.available_memory_critical_pct,
                "load_per_core_warn": self.thresholds.load_per_core_warn,
                "load_per_core_critical": self.thresholds.load_per_core_critical,
                "automation_memory_soft_mb": self.thresholds.automation_memory_soft_mb,
                "automation_memory_hard_mb": self.thresholds.automation_memory_hard_mb,
            },
            "snapshot": self.snapshot.to_dict(),
        }


def resource_history_path(root: str | os.PathLike[str] | None = None) -> Path:
    base = Path(root) if root else Path(os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd())
    return base / "logs" / "browser" / "resource_history.jsonl"


def append_resource_history(snapshot: ResourceSnapshot, state: str, *,
                            root: str | os.PathLike[str] | None = None,
                            max_lines: int = 1500) -> None:
    """Append one measured governor sample to ``logs/browser/resource_history.jsonl``.

    Real measurements only (never simulated); bounded to ``max_lines`` (oldest dropped).
    Best-effort: a history write failure must never affect admission decisions.
    Disable with ``MK_RESOURCE_HISTORY=0``.
    """
    if os.environ.get("MK_RESOURCE_HISTORY", "1").strip().lower() in {"0", "false", "no", "off"}:
        return
    try:
        path = resource_history_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": round(float(snapshot.timestamp or time.time()), 1),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(snapshot.timestamp or time.time())),
            "state": str(state or ""),
            "avail_pct": round(float(snapshot.available_memory_pct), 1),
            "avail_mb": round(float(snapshot.available_memory_mb), 1),
            "total_mb": round(float(snapshot.total_memory_mb), 1),
            "automation_rss_mb": round(float(snapshot.automation_rss_mb), 1),
            "automation_processes": int(snapshot.automation_processes),
            "load_per_core": round(float(snapshot.load_per_core), 2),
        }
        lines: list[str] = []
        if path.is_file():
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
        lines.append(json.dumps(row, sort_keys=True))
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
        tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - history is additive
        pass


def main(argv: list[str] | None = None) -> int:
    """Diagnostic CLI: print one resource snapshot + governor decision as JSON."""

    snapshot = collect_snapshot()
    governor = ResourceGovernor()
    state = governor.effective_mode(snapshot)
    payload = {
        "state": state,
        "snapshot": snapshot.to_dict(),
        "apply_limit_base3": governor.apply_limit(3),
        "discovery_limit_base3": governor.discovery_limit(3),
    }
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
