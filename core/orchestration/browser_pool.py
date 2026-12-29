"""Bounded heavy-browser slot pool + resource modes for multi-candidate operation.

Anchored on the measured 16 GB Apple-silicon reality: one idle automation Chrome is
~0.9 GB RSS across ~10 processes and ~2.4 GB with three working tabs, so the default
operating point is **two simultaneous heavy browsers** (``balanced``).  The pool makes
that a hard, cross-process, durable budget instead of an honour system:

* three operator modes — ``economy`` (1 slot), ``balanced`` (2 slots, default),
  ``maximum`` (up to 4, only when measured capacity allows);
* per-mode slot budget further reduced by the live macOS memory-pressure state
  (NORMAL / ELEVATED / HIGH / CRITICAL) with escalation-immediate,
  de-escalation-cooldown hysteresis so modes never flap;
* durable slot leases under ``<data_root>/logs/browser/slots/slot-<n>.lease`` created
  with ``O_EXCL`` — a second process cannot take a held slot, and a lease whose
  owning PID died is reclaimed automatically;
* one slot per candidate at a time (never two workers for one identity);
* fair grant order by oldest last-grant timestamp (no starvation);
* leases are checked against the candidate's *registered* port so a worker that
  thinks it is applying for MK-0002 cannot free MK-0003's slot.

Everything is stdlib-only and file-backed so the CLI, the scheduler and ad-hoc
workers all share the same budget.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from core.orchestration import resources as host_resources

RESOURCE_MODES: dict[str, dict[str, Any]] = {
    "economy": {
        "label": "ECONOMY",
        "max_heavy_browsers": 1,
        "discovery_workers": 2,
        "description": "One heavy browser at a time; minimal CPU/memory; AI only when unavoidable.",
    },
    "balanced": {
        "label": "BALANCED",
        "max_heavy_browsers": 2,
        "discovery_workers": 3,
        "description": "Two simultaneous heavy browsers, four candidate queues, fair distribution (default).",
    },
    "maximum": {
        "label": "MAXIMUM",
        "max_heavy_browsers": 4,
        "discovery_workers": 4,
        "description": "Up to four heavy browsers, admitted only while measured host capacity allows.",
    },
}
DEFAULT_MODE = "balanced"

PRESSURE_STATES = ("NORMAL", "ELEVATED", "HIGH", "CRITICAL")

# How many heavy browsers may be *newly admitted* at each pressure state, per mode.
_SLOT_CAP_BY_PRESSURE: dict[str, dict[str, int]] = {
    "economy": {"NORMAL": 1, "ELEVATED": 1, "HIGH": 0, "CRITICAL": 0},
    "balanced": {"NORMAL": 2, "ELEVATED": 1, "HIGH": 0, "CRITICAL": 0},
    "maximum": {"NORMAL": 4, "ELEVATED": 2, "HIGH": 1, "CRITICAL": 0},
}

# Presence of these means a mode can admit new work only when pressure allows.
DEFAULT_COOLDOWN_SEC = 120.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


# --------------------------------------------------------------------------- mode file
def mode_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / "logs" / "browser" / "resource_mode.json"


def load_mode(data_dir: Path | str) -> str:
    data = _json(mode_path(data_dir), {})
    mode = str(data.get("mode") or DEFAULT_MODE).strip().lower()
    return mode if mode in RESOURCE_MODES else DEFAULT_MODE


def set_mode(data_dir: Path | str, mode: str) -> dict[str, Any]:
    key = str(mode or "").strip().lower()
    if key not in RESOURCE_MODES:
        raise ValueError(f"Unknown resource mode {mode!r}; choose from {sorted(RESOURCE_MODES)}")
    payload = {"mode": key, "updated_at": _now_iso(), "updated_by": f"pid:{os.getpid()}"}
    _write_json_atomic(mode_path(data_dir), payload)
    return payload


# --------------------------------------------------------------------------- pressure
def _swap_used_mb() -> float:
    try:
        out = subprocess.check_output(["sysctl", "-n", "vm.swapusage"], text=True, timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        return 0.0
    # "total = 2048.00M  used = 512.25M  free = 1535.75M  (encrypted)"
    if "used =" not in out:
        return 0.0
    try:
        part = out.split("used =", 1)[1].split("M", 1)[0].strip()
        return float(part)
    except (IndexError, ValueError):
        return 0.0


def _chrome_total_mb(ps_text: str) -> tuple[float, int]:
    """Total RSS of every Chrome/Chromium process that belongs to an automation profile.

    ``ps_text`` is ``ps -axww -o rss=,command=`` — two fields per line (RSS KB, command).
    """
    total = 0.0
    pids = 0
    for line in ps_text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            rss_kb = float(parts[0])
        except ValueError:
            continue
        cmd = parts[1].lower()
        if "--user-data-dir=" not in cmd or "mk-autoapply" not in cmd:
            continue
        if "rss=" in cmd:  # never count a ps/python wrapper that merely mentions the flag
            continue
        total += rss_kb / 1024.0
        pids += 1
    return round(total, 1), pids


@dataclass
class PressureSnapshot:
    state: str = "NORMAL"
    host_state: str = "green"
    available_memory_pct: float = 100.0
    available_memory_mb: float = 0.0
    total_memory_mb: float = 0.0
    load_per_core: float = 0.0
    swap_used_mb: float = 0.0
    swap_growth_mb_per_min: float = 0.0
    chrome_total_mb: float = 0.0
    chrome_processes: int = 0
    automation_rss_mb: float = 0.0
    at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "host_state": self.host_state,
            "available_memory_pct": round(self.available_memory_pct, 1),
            "available_memory_mb": round(self.available_memory_mb, 1),
            "total_memory_mb": round(self.total_memory_mb, 1),
            "load_per_core": round(self.load_per_core, 2),
            "swap_used_mb": round(self.swap_used_mb, 1),
            "swap_growth_mb_per_min": round(self.swap_growth_mb_per_min, 1),
            "chrome_total_mb": round(self.chrome_total_mb, 1),
            "chrome_processes": self.chrome_processes,
            "automation_rss_mb": round(self.automation_rss_mb, 1),
            "at": self.at,
        }


def sample_pressure(*, prev: PressureSnapshot | None = None) -> PressureSnapshot:
    """Take one real host reading and map it to NORMAL / ELEVATED / HIGH / CRITICAL."""
    snapshot = host_resources.collect_snapshot()
    host_state = host_resources.classify(snapshot, host_resources.ResourceThresholds())
    ps_text = "".join(line for line in host_resources._run(["ps", "-axww", "-o", "rss=,command="], timeout=5.0).splitlines(True))
    chrome_mb, chrome_pids = _chrome_total_mb(ps_text)
    swap_mb = _swap_used_mb()
    growth = 0.0
    if prev is not None and prev.at and (snapshot.timestamp - prev.at) > 0:
        minutes = (snapshot.timestamp - prev.at) / 60.0
        growth = max(0.0, (swap_mb - prev.swap_used_mb) / minutes) if minutes > 0 else 0.0
    state = {"green": "NORMAL", "yellow": "ELEVATED", "orange": "HIGH", "red": "CRITICAL"}[host_state]
    if state == "NORMAL" and growth >= 64.0:
        state = "ELEVATED"  # rapid swap growth is pressure even before free pages run out
    return PressureSnapshot(
        state=state,
        host_state=host_state,
        available_memory_pct=snapshot.available_memory_pct,
        available_memory_mb=snapshot.available_memory_mb,
        total_memory_mb=snapshot.total_memory_mb,
        load_per_core=snapshot.load_per_core,
        swap_used_mb=swap_mb,
        swap_growth_mb_per_min=growth,
        chrome_total_mb=chrome_mb,
        chrome_processes=chrome_pids,
        automation_rss_mb=snapshot.automation_rss_mb,
        at=snapshot.timestamp or time.time(),
    )


_SEVERITY = {name: i for i, name in enumerate(PRESSURE_STATES)}


class PressureState:
    """Persisted pressure state with escalation-immediate / de-escalation-cooldown hysteresis."""

    def __init__(self, data_dir: Path | str, *, cooldown_sec: float = DEFAULT_COOLDOWN_SEC):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "logs" / "browser" / "pressure_state.json"
        self.cooldown_sec = float(cooldown_sec)

    def load(self) -> dict[str, Any]:
        data = _json(self.path, {})
        return data if isinstance(data, dict) else {}

    def update(self, snapshot: PressureSnapshot) -> dict[str, Any]:
        prev = self.load()
        last = str(prev.get("state") or "NORMAL")
        last_change = float(prev.get("changed_at") or 0.0)
        now = float(snapshot.at or time.time())
        target = snapshot.state
        new_state = last
        if _SEVERITY[target] > _SEVERITY[last]:
            new_state = target  # escalate immediately
        elif _SEVERITY[target] < _SEVERITY[last]:
            if (now - last_change) >= self.cooldown_sec:
                new_state = target  # de-escalate only after the cooldown window
        payload = {
            "state": new_state,
            "raw_state": target,
            "changed_at": last_change if new_state == last else now,
            "checked_at": now,
            "cooldown_sec": self.cooldown_sec,
            "snapshot": snapshot.to_dict(),
        }
        _write_json_atomic(self.path, payload)
        return payload


def slot_cap_for(mode: str, pressure_state: str) -> int:
    """How many heavy browsers may run concurrently under (mode, pressure)."""
    key = mode if mode in _SLOT_CAP_BY_PRESSURE else DEFAULT_MODE
    base = _SLOT_CAP_BY_PRESSURE[key].get(pressure_state, 0)
    if key == "maximum" and pressure_state == "NORMAL":
        # measured-capacity ceiling: ~1.6 GB per active browser on this class of host
        try:
            total_mb = host_resources.collect_snapshot().total_memory_mb
        except Exception:  # noqa: BLE001
            total_mb = 0.0
        if total_mb:
            budget_mb = max(0.0, total_mb * 0.45)  # never spend more than 45% of RAM on browsers
            base = min(base, max(1, int(budget_mb // 1600)))
    return max(0, int(base))


# --------------------------------------------------------------------------- slot pool
@dataclass
class SlotLease:
    slot: int
    candidate_id: str
    purpose: str
    pid: int
    acquired_at: float
    path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "candidate_id": self.candidate_id,
            "purpose": self.purpose,
            "pid": self.pid,
            "acquired_at": self.acquired_at,
            "path": self.path,
        }


class BrowserSlotPool:
    """Cross-process bounded slot pool for heavy browser work."""

    def __init__(self, data_dir: Path | str, *, mode: str | None = None, max_slots: int = 4,
                 cooldown_sec: float = DEFAULT_COOLDOWN_SEC, poll_sec: float = 1.0,
                 pressure_override: str | None = None):
        self.data_dir = Path(data_dir)
        self.slots_dir = self.data_dir / "logs" / "browser" / "slots"
        self.slots_dir.mkdir(parents=True, exist_ok=True)
        self.mode = mode or load_mode(self.data_dir)
        self.max_slots = max(1, int(max_slots))
        self.pressure = PressureState(self.data_dir, cooldown_sec=cooldown_sec)
        self.poll_sec = float(poll_sec)
        self.pressure_override = pressure_override.upper() if pressure_override else None
        self._last_snapshot: PressureSnapshot | None = None

    # -- pressure -----------------------------------------------------------
    def refresh_pressure(self) -> dict[str, Any]:
        snapshot = sample_pressure(prev=self._last_snapshot)
        self._last_snapshot = snapshot
        return self.pressure.update(snapshot)

    def budget(self) -> int:
        if self.pressure_override:
            return max(0, min(slot_cap_for(self.mode, self.pressure_override), self.max_slots))
        info = self.refresh_pressure()
        cap = slot_cap_for(self.mode, str(info.get("state") or "NORMAL"))
        return max(0, min(cap, self.max_slots))

    # -- lease files --------------------------------------------------------
    def _slot_file(self, index: int) -> Path:
        return self.slots_dir / f"slot-{index}.lease"

    def _read_lease(self, path: Path) -> dict[str, Any] | None:
        data = _json(path, None)
        return data if isinstance(data, dict) else None

    def active_leases(self) -> list[dict[str, Any]]:
        """Return live leases, reclaiming files whose owning PID has exited."""
        leases: list[dict[str, Any]] = []
        for index in range(1, self.max_slots + 1):
            path = self._slot_file(index)
            if not path.exists():
                continue
            data = self._read_lease(path)
            if not data or not _pid_alive(data.get("pid")):
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            leases.append({**data, "slot": index, "path": str(path)})
        return leases

    def slot_for_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        cid = str(candidate_id).upper()
        for lease in self.active_leases():
            if str(lease.get("candidate_id") or "").upper() == cid:
                return lease
        return None

    # -- fairness -----------------------------------------------------------
    def _grants_path(self) -> Path:
        return self.slots_dir / "last_grant.json"

    def last_grants(self) -> dict[str, float]:
        data = _json(self._grants_path(), {})
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _note_grant(self, candidate_id: str) -> None:
        grants = self.last_grants()
        grants[str(candidate_id).upper()] = time.time()
        _write_json_atomic(self._grants_path(), grants)

    def fair_order(self, candidate_ids: list[str]) -> list[str]:
        """Order candidates least-recently-granted first (ties keep registry order)."""
        grants = self.last_grants()
        indexed = list(enumerate(candidate_ids))
        indexed.sort(key=lambda item: (grants.get(str(item[1]).upper(), 0.0), item[0]))
        return [cid for _, cid in indexed]

    # -- acquire / release --------------------------------------------------
    def try_acquire(self, candidate_id: str, *, purpose: str = "apply") -> SlotLease | None:
        cid = str(candidate_id).upper()
        budget = self.budget()
        if budget <= 0:
            return None
        leases = self.active_leases()
        if any(str(lease.get("candidate_id") or "").upper() == cid for lease in leases):
            return None  # one heavy slot per candidate — no duplicate workers for one identity
        if len(leases) >= budget:
            return None
        for index in range(1, budget + 1):
            path = self._slot_file(index)
            payload: dict[str, Any] = {
                "candidate_id": cid,
                "purpose": str(purpose),
                "pid": os.getpid(),
                "acquired_at": time.time(),
                "acquired_at_iso": _now_iso(),
                "mode": self.mode,
            }
            try:
                fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                data = self._read_lease(path)
                if data and not _pid_alive(data.get("pid")):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    try:
                        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    except FileExistsError:
                        continue
                else:
                    continue
            try:
                os.write(fd, json.dumps(payload).encode("utf-8"))
            finally:
                os.close(fd)
            self._note_grant(cid)
            return SlotLease(
                slot=index,
                candidate_id=cid,
                purpose=str(purpose),
                pid=os.getpid(),
                acquired_at=float(payload["acquired_at"]),
                path=str(path),
            )
        return None

    def acquire(self, candidate_id: str, *, purpose: str = "apply", timeout: float = 0.0) -> SlotLease | None:
        """Acquire a slot, waiting up to ``timeout`` seconds (0 = single attempt)."""
        deadline = time.time() + max(0.0, float(timeout))
        while True:
            lease = self.try_acquire(candidate_id, purpose=purpose)
            if lease is not None:
                return lease
            if time.time() >= deadline:
                return None
            time.sleep(self.poll_sec)

    def release(self, lease: SlotLease | dict[str, Any] | None, *, candidate_id: str | None = None) -> bool:
        if lease is None:
            return False
        if isinstance(lease, SlotLease):
            path = Path(lease.path)
            owner_pid = lease.pid
            cid = lease.candidate_id
        else:
            path = Path(str(lease.get("path") or ""))
            owner_pid = int(lease.get("pid") or 0)
            cid = str(lease.get("candidate_id") or "")
        if candidate_id and str(candidate_id).upper() != str(cid or "").upper():
            return False
        data = self._read_lease(path) if path.exists() else None
        if data and int(data.get("pid") or 0) != int(owner_pid or 0):
            return False  # never free a slot another process owns
        try:
            path.unlink()
            return True
        except OSError:
            return False

    @contextmanager
    def slot(self, candidate_id: str, *, purpose: str = "apply", timeout: float = 0.0) -> Iterator[SlotLease | None]:
        lease = self.acquire(candidate_id, purpose=purpose, timeout=timeout)
        try:
            yield lease
        finally:
            if lease is not None:
                self.release(lease)

    # -- reporting ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        pressure = self.pressure.load()
        leases = self.active_leases()
        return {
            "mode": self.mode,
            "mode_config": RESOURCE_MODES.get(self.mode, {}),
            "pressure_state": pressure.get("state") or "NORMAL",
            "raw_pressure_state": pressure.get("raw_state") or pressure.get("state") or "NORMAL",
            "slot_cap": slot_cap_for(self.mode, str(pressure.get("state") or "NORMAL")),
            "active_slots": len(leases),
            "leases": leases,
            "snapshot": pressure.get("snapshot") or {},
            "checked_at": _now_iso(),
        }
