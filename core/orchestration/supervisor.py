"""Parallel campaign supervisor: one process per worker, bounded apply tabs.

Replaces the sequential shell loop (run platform A, wait, run platform B...) with
independent OS-process workers started in the same execution cycle. Playwright's
sync API is not thread-safe, so workers are subprocesses, each attaching to the
shared Chrome CDP session with its own tab(s).

Controls (file based, matching the existing STOP/PAUSE convention):
    STOP            graceful stop of every worker (SIGTERM after grace period)
    PAUSE           do not start new workers; running workers finish current work
    logs/orchestrator/workers/<id>.pause    do not restart this worker
    logs/orchestrator/workers/<id>.stop     stop this worker
    logs/orchestrator/workers/<id>.restart  restart this worker now
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from core.common.locks import pid_alive
from core.orchestration.config import ExecutionConfig
from core.orchestration.resources import ResourceGovernor
from core.orchestration.workers import (
    APPLY_KIND,
    DISCOVERY_KIND,
    RECONCILE_KIND,
    WorkerSpec,
    build_workers,
    ordered_apply_workers,
)

TERMINAL_STATES = {"completed", "failed", "stopped", "unsupported", "paused"}


def stop_marker_path(root: Path | str) -> Path:
    return Path(root) / "STOP"


def pause_marker_path(root: Path | str) -> Path:
    return Path(root) / "PAUSE"


def state_path_for(state_dir: Path) -> Path:
    return state_dir / "state.json"


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def find_existing_runner_pids(root: Path | str | None = None) -> list[tuple[int, str]]:
    """Find an already running campaign runner that would overlap irreversible work."""
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    markers = ("scripts/run.py", "ats_family_worker.py", "portal_batch.py",
               "orchestration.supervisor", "supervise.py")
    me = os.getpid()
    found: list[tuple[int, str]] = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid = int(parts[0])
        cmd = parts[1]
        if pid == me:
            continue
        if any(m in cmd for m in markers) and pid_alive(pid):
            # Keep the full command line: candidate filtering needs "--candidate <id>",
            # which can sit beyond the first 160 characters for absolute-path launches.
            found.append((pid, cmd))
    return found


class WorkerHandle:
    def __init__(self, spec: WorkerSpec, log_path: Path):
        self.spec = spec
        self.log_path = log_path
        self.proc: subprocess.Popen | None = None
        self.attempts = 0
        self.state = "unsupported" if not spec.supported else "pending"
        self.exit_code: int | None = None
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.last_activity_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.spec.id,
            "label": self.spec.label,
            "kind": self.spec.kind,
            "platform": self.spec.platform,
            "supported": self.spec.supported,
            "uses_browser": self.spec.uses_browser,
            "target": self.spec.target,
            "state": self.state,
            "attempts": self.attempts,
            "pid": self.proc.pid if self.proc is not None else None,
            "exit_code": self.exit_code,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "last_activity_at": self.last_activity_at,
            "log": str(self.log_path),
            "argv": list(self.spec.argv),
            "note": self.spec.note,
        }


class Supervisor:
    def __init__(
        self,
        root: Path | str,
        *,
        candidate: str = "MK-0001",
        config_path: str = "config.yaml",
        execution: ExecutionConfig | None = None,
        workers: list[WorkerSpec] | None = None,
        send: bool = True,
        state_dir: Path | str | None = None,
        tick_interval: float = 0.5,
        max_seconds: float | None = None,
        allow_existing: bool = False,
        stop_grace_sec: float = 60.0,
        printer: Callable[[str], None] = print,
    ) -> None:
        self.root = Path(root)
        self.candidate = candidate
        self.config_path = config_path
        self.execution = (execution or ExecutionConfig()).validate()
        self.state_dir = Path(state_dir) if state_dir else self.root / "logs" / "orchestrator"
        self.workers_dir = self.state_dir / "workers"
        self.tick_interval = float(tick_interval)
        self.resources = ResourceGovernor.from_execution(self.execution) if self.execution.resource_guard else None
        self._last_resource_state = self.resources.state if self.resources else ""
        self.max_seconds = max_seconds
        self.allow_existing = allow_existing
        self.stop_grace_sec = float(stop_grace_sec)
        self.printer = printer
        self._lock_fd: int | None = None
        self.handles: dict[str, WorkerHandle] = {}
        if workers is None:
            try:
                import yaml
                cfg_file = Path(config_path)
                if not cfg_file.is_absolute():
                    cfg_file = self.root / cfg_file
                cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
            except Exception:
                cfg = {}
            workers = build_workers(cfg, candidate=candidate, config_path=config_path,
                                    send=send, targets=self.execution.targets)
        for spec in workers:
            self.handles[spec.id] = WorkerHandle(spec, self.workers_dir / f"{spec.id}.log")
        self._apply_order = ordered_apply_workers(list(workers), self.execution.apply_priority)
        self._started_at: float | None = None
        self._last_reconcile_at = 0.0
        self._stop_requested_at: float | None = None
        self._done = False

    # ------------------------------------------------------------- bookkeeping
    def _state_dir_ready(self) -> None:
        self.workers_dir.mkdir(parents=True, exist_ok=True)

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "orchestration.v1",
            "candidate": self.candidate,
            "root": str(self.root),
            "supervisor_pid": os.getpid(),
            "started_at": self._started_at,
            "updated_at": time.time(),
            "mode": self.execution.mode,
            "concurrency": self.execution.to_dict(),
            "resources": self.resources.to_dict() if self.resources else None,
            "workers": {wid: h.to_dict() for wid, h in self.handles.items()},
        }

    def _save_state(self) -> None:
        self._state_dir_ready()
        atomic_write_json(state_path_for(self.state_dir), self.snapshot())

    def _acquire_singleton(self) -> bool:
        self._state_dir_ready()
        lock_path = self.state_dir / "supervisor.lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()} {time.time():.0f}\n".encode())
        self._lock_fd = fd
        return True

    def _release_singleton(self) -> None:
        if self._lock_fd is not None:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self._lock_fd)
                self._lock_fd = None

    # ------------------------------------------------------------- lifecycle
    def run(self) -> int:
        self._state_dir_ready()
        if not self._acquire_singleton():
            self.printer("[orchestrator] another supervisor holds the lock — refusing to start")
            return 3
        try:
            if not self.allow_existing:
                # Ignore runners that explicitly belong to a different candidate
                # (e.g. a sibling candidate's scheduler tick), keep same-candidate and
                # candidate-less (legacy) runners as blockers.
                existing = [
                    (pid, cmd)
                    for pid, cmd in find_existing_runner_pids(self.root)
                    if f"--candidate {self.candidate}" in cmd or "--candidate " not in cmd
                ]
                if existing:
                    self.printer(f"[orchestrator] existing runner(s) active {existing[:3]} — stop them first")
                    return 4
            self._started_at = time.time()
            self._engine_startup_hygiene()
            self._save_state()
            previous = {}
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    previous[sig] = signal.signal(sig, lambda *_: self.request_stop())
                except (ValueError, OSError):
                    pass
            start_mono = time.monotonic()
            try:
                while not self._done:
                    self.tick()
                    if self.max_seconds is not None and time.monotonic() - start_mono >= self.max_seconds:
                        break
                    if self._all_terminal():
                        self._done = True
                        break
                    if self._stop_requested_at is not None and not self.handles_running():
                        self._done = True
                        break
                    time.sleep(self.tick_interval)
            finally:
                self._terminate_all()
                self._save_state()
                for sig, handler in previous.items():
                    try:
                        signal.signal(sig, handler)
                    except (ValueError, OSError):
                        pass
            return 0
        finally:
            self._release_singleton()

    def _engine_startup_hygiene(self) -> None:
        """Prune dead engine registry entries and report orphan/idle lightweight engines (P4 recovery).

        Read-only: never terminates anything here. ``maintenance_tick.py --engine-hygiene --apply``
        performs the actual cleanup.
        """
        try:
            from core.orchestration.engine_hygiene import inspect_engines

            rep = inspect_engines(idle_timeout_min=10)
            if rep.get("orphan_count"):
                pids = [o.get("pid") for o in rep.get("orphans", [])[:5]]
                self.printer(f"[orchestrator] lightweight-engine orphans at startup: pids={pids}")
            if rep.get("managed_count"):
                self.printer(
                    f"[orchestrator] {rep['managed_count']} managed lightweight engine(s) running at startup "
                    f"(idle-eligible={len(rep.get('eligible_pids') or [])})"
                )
        except Exception:  # noqa: BLE001 - hygiene is advisory; never block supervisor startup
            return

    def _tab_hygiene(self) -> None:
        """Run the TabManager watchdog sweep every MK_TAB_MONITOR_INTERVAL_SEC (fail-open)."""
        try:
            from core.browser.tab_manager import TabLimits, TabManager

            interval = max(5, int(TabLimits.from_env().monitor_interval_seconds))
            now = time.monotonic()
            if now - getattr(self, "_last_tab_sweep", 0.0) < interval:
                return
            self._last_tab_sweep = now
            port = None
            try:
                from core.common.browser import resolve_cdp_port

                port = resolve_cdp_port()
            except Exception:
                port = None
            mgr = TabManager(self.root, candidate=self.candidate, port=port)
            rep = mgr.watchdog_sweep(apply=True, skip_live_owners=True)
            closed = rep.get("closed") or []
            if closed:
                self.printer(f"[tabs] watchdog closed {len(closed)} tab(s): {rep.get('reasons')}")
            if port:
                cap_rep = mgr.enforce_cdp_tab_cap()
                cap_closed = cap_rep.get("closed") or []
                if cap_closed:
                    self.printer(
                        f"[tabs] excess sweep closed {len(cap_closed)} tab(s) "
                        f"({cap_rep.get('open_before')}->{cap_rep.get('open_after')}): {cap_rep.get('reasons')}"
                    )
        except Exception:
            return

    def request_stop(self) -> None:
        if self._stop_requested_at is None:
            self._stop_requested_at = time.monotonic()
            self.printer("[orchestrator] stop requested — waiting for workers to finish current step")

    # -------------------------------------------------------------- scheduling
    def handles_running(self) -> bool:
        return any(h.proc is not None and h.proc.poll() is None for h in self.handles.values())

    def _all_terminal(self) -> bool:
        try:
            cooldown = float(os.environ.get("MK_RECYCLE_COOLDOWN_SEC", "180"))
        except Exception:
            cooldown = 180.0
        keep_alive = os.environ.get("MK_SUPERVISOR_KEEP_ALIVE", "").strip().lower() in ("1", "true", "yes", "on")
        for h in self.handles.values():
            if h.spec.kind == RECONCILE_KIND:
                continue
            if h.state not in TERMINAL_STATES:
                return False
            # With keep-alive (the long-running campaign daemon) a completed fleet is recycled
            # by _recycle_completed, so it is not "done"; without it (one-shot runs, tests) the
            # supervisor exits as soon as every worker is terminal.
            if keep_alive and h.state == "completed" and cooldown > 0:
                return False
        return True

    def _worker_control(self, wid: str) -> tuple[bool, bool, bool]:
        base = self.workers_dir
        return (
            (base / f"{wid}.pause").exists(),
            (base / f"{wid}.stop").exists(),
            (base / f"{wid}.restart").exists(),
        )

    def _poll_resources(self) -> None:
        """Sample host pressure; log mode transitions; admission is gated in _start_*."""
        if self.resources is None:
            return
        state = self.resources.sample()
        if state != self._last_resource_state:
            snap = self.resources.snapshot
            self.printer(
                f"[resources] {self._last_resource_state or '-'} -> {state} | "
                f"mem_avail={snap.available_memory_pct:.0f}% load/core={snap.load_per_core:.2f} "
                f"auto_rss={snap.automation_rss_mb:.0f}MB procs={snap.automation_processes}"
            )
            self._last_resource_state = state

    def tick(self) -> None:
        if stop_marker_path(self.root).exists() and self._stop_requested_at is None:
            self.request_stop()
        self._reap()
        self._apply_controls()
        self._poll_resources()
        self._recycle_completed()
        self._ensure_browser()
        self._tab_hygiene()
        if self._stop_requested_at is not None:
            elapsed = time.monotonic() - self._stop_requested_at
            if elapsed >= self.stop_grace_sec and self.handles_running():
                self.printer("[orchestrator] stop grace elapsed — terminating remaining workers")
                for wid in list(self.handles):
                    self._terminate_worker(wid, grace=5.0)
                self._reap()
        self._maybe_start_reconcile()
        if not self._paused() and self._stop_requested_at is None:
            self._start_non_apply()
            self._start_apply()
        self._save_state()

    def _paused(self) -> bool:
        return pause_marker_path(self.root).exists()

    def _apply_controls(self) -> None:
        for wid, handle in self.handles.items():
            paused_flag, stop_flag, restart_flag = self._worker_control(wid)
            if restart_flag:
                try:
                    (self.workers_dir / f"{wid}.restart").unlink()
                except OSError:
                    pass
                if handle.proc is not None and handle.proc.poll() is None:
                    self._terminate_worker(wid, grace=min(5.0, self.stop_grace_sec))
                handle.attempts = 0
                handle.exit_code = None
                handle.state = "pending"
            if stop_flag and handle.state not in ("completed", "stopped", "unsupported"):
                if handle.proc is not None and handle.proc.poll() is None:
                    self._terminate_worker(wid)
                handle.state = "stopped"
            if paused_flag and handle.state == "pending":
                handle.state = "paused"
            if not paused_flag and handle.state == "paused":
                handle.state = "pending"

    def _reap(self) -> None:
        for wid, handle in self.handles.items():
            proc = handle.proc
            if proc is None:
                continue
            rc = proc.poll()
            if rc is None:
                continue
            handle.proc = None
            handle.exit_code = rc
            handle.finished_at = time.time()
            handle.last_activity_at = handle.finished_at
            paused_flag, stop_flag, _ = self._worker_control(wid)
            if rc == 0:
                if handle.spec.kind == RECONCILE_KIND:
                    handle.state = "idle"
                    self._last_reconcile_at = time.monotonic()
                elif paused_flag:
                    handle.state = "paused"
                elif stop_flag:
                    handle.state = "stopped"
                else:
                    handle.state = "completed"
            else:
                if stop_flag:
                    handle.state = "stopped"
                elif paused_flag:
                    handle.state = "paused"
                elif (self.execution.fail_independently
                      and handle.attempts <= self.execution.worker_restart_limit
                      and self._stop_requested_at is None):
                    handle.state = "pending"
                else:
                    handle.state = "failed"
            self.printer(f"[orchestrator] worker {wid} exited rc={rc} -> {handle.state}")

    def _ensure_browser(self) -> None:
        """Watchdog: relaunch the persistent Chrome when CDP 9222 disappears mid-campaign."""
        now = time.monotonic()
        if now - getattr(self, "_last_browser_check", 0.0) < 15.0:
            return
        self._last_browser_check = now
        if not any(h.spec.uses_browser and h.spec.supported for h in self.handles.values()):
            return
        from core.common.browser import resolve_cdp_port
        port = resolve_cdp_port() or 9222
        for _probe in range(3):
            try:
                import urllib.request
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3.0) as resp:
                    resp.read()
                return
            except Exception:
                time.sleep(0.8)
        self.printer("[orchestrator] Chrome CDP down — relaunching persistent browser")
        try:
            from core.common.browser import ensure_chrome_open, _ensure_page_target
            ensure_chrome_open(profile_dir=str(self.root / "user_data"), port=port)
            _ensure_page_target(port)
            self.printer(f"[orchestrator] Chrome relaunched on CDP {port}")
        except Exception as exc:
            self.printer(f"[orchestrator] Chrome relaunch failed: {type(exc).__name__}")

    def _recycle_completed(self) -> None:
        """Re-pend completed/failed workers after a cooldown so discovery/apply keep flowing."""
        if self._paused() or self._stop_requested_at is not None:
            return
        try:
            cooldown = float(os.environ.get("MK_RECYCLE_COOLDOWN_SEC", "180"))
        except Exception:
            cooldown = 180.0
        try:
            revive = float(os.environ.get("MK_FAILED_REVIVE_SEC", "0"))
        except Exception:
            revive = 0.0
        now = time.time()
        if cooldown > 0:
            for wid, handle in self.handles.items():
                if handle.state != "completed" or handle.spec.kind == RECONCILE_KIND:
                    continue
                if handle.finished_at is None:
                    continue
                wait = cooldown + (60.0 if handle.spec.kind == APPLY_KIND else 0.0)
                if (now - handle.finished_at) < wait:
                    continue
                paused_flag, stop_flag, _ = self._worker_control(wid)
                if paused_flag or stop_flag:
                    continue
                handle.state = "pending"
                self.printer(f"[orchestrator] recycling completed worker {wid} after {int(now - handle.finished_at)}s")
        if revive > 0:
            # A transient outage (DNS loss, browser crash) burns through worker_restart_limit and
            # leaves the worker in "failed" forever.  Revive failed workers after a long
            # cooldown with a fresh attempt budget so the campaign recovers on its own.
            for wid, handle in self.handles.items():
                if handle.state != "failed" or handle.spec.kind == RECONCILE_KIND:
                    continue
                if handle.finished_at is None:
                    continue
                if (now - handle.finished_at) < revive:
                    continue
                paused_flag, stop_flag, _ = self._worker_control(wid)
                if paused_flag or stop_flag:
                    continue
                handle.state = "pending"
                handle.attempts = 0
                handle.exit_code = None
                self.printer(f"[orchestrator] reviving failed worker {wid} after {int(now - handle.finished_at)}s")

    def _origin_of(self, spec: WorkerSpec) -> str:
        if spec.platform == "ats":
            return spec.id  # per-family ATS workers are independent origins
        return spec.platform

    def _running_count(self, kind: str) -> int:
        return sum(1 for h in self.handles.values()
                   if h.spec.kind == kind and h.proc is not None and h.proc.poll() is None)

    def _maybe_start_reconcile(self) -> None:
        for handle in self.handles.values():
            if handle.spec.kind != RECONCILE_KIND or not handle.spec.supported:
                continue
            if handle.proc is not None and handle.proc.poll() is None:
                continue
            if handle.state in ("failed", "stopped"):
                continue
            now = time.monotonic()
            if handle.state == "idle" and (now - self._last_reconcile_at) < self.execution.reconcile_interval_sec:
                continue
            if handle.state == "idle":
                handle.state = "pending"
            if handle.state == "pending":
                self._start_worker(handle)

    def _start_non_apply(self) -> None:
        running = self._running_count(DISCOVERY_KIND)
        cap = self.execution.discovery_concurrency
        if self.resources is not None:
            if not self.resources.allows_new_discovery():
                return
            cap = min(cap, self.resources.discovery_limit(cap))
        if cap <= 0:
            return
        from core.orchestration import engine_routing

        for handle in self.handles.values():
            if handle.spec.kind != DISCOVERY_KIND or handle.state != "pending":
                continue
            if running >= cap:
                break
            paused_flag, stop_flag, _ = self._worker_control(handle.spec.id)
            if paused_flag or stop_flag:
                continue
            # Opt-in router gate (MK_SUPERVISOR_ENGINE_ROUTING / _ADVISORY): no-op by default.
            allowed, _info = engine_routing.worker_gate(
                self.root, worker_kind="discovery", platform=self._origin_of(handle.spec) or "",
                worker_id=handle.spec.id,
            )
            if not allowed:
                continue
            self._start_worker(handle)
            running += 1

    def _start_apply(self) -> None:
        active = [h for h in self.handles.values()
                  if h.spec.kind == APPLY_KIND and h.proc is not None and h.proc.poll() is None]
        cap = self.execution.application_tab_concurrency
        if self.resources is not None:
            if not self.resources.allows_new_apply():
                return
            cap = min(cap, self.resources.apply_limit(cap))
        if cap <= 0:
            return
        if len(active) >= cap:
            return
        occupied_origins = {self._origin_of(h.spec) for h in active}
        from core.orchestration import engine_routing

        for spec in self._apply_order:
            if len(active) >= cap:
                break
            handle = self.handles[spec.id]
            if handle.state != "pending":
                continue
            paused_flag, stop_flag, _ = self._worker_control(spec.id)
            if paused_flag or stop_flag:
                continue
            origin = self._origin_of(spec)
            allowed, _info = engine_routing.worker_gate(
                self.root, worker_kind="application", platform=origin or "", worker_id=spec.id,
            )
            if not allowed:
                continue
            if self.execution.per_origin_submission_concurrency == 1 and origin in occupied_origins:
                continue
            if self.execution.per_origin_submission_concurrency > 1:
                same_origin = sum(1 for h in active if self._origin_of(h.spec) == origin)
                if same_origin >= self.execution.per_origin_submission_concurrency:
                    continue
            self._start_worker(handle)
            occupied_origins.add(origin)
            active.append(handle)

    def _start_worker(self, handle: WorkerHandle) -> None:
        spec = handle.spec
        self._state_dir_ready()
        env = dict(os.environ)
        env.pop("MK_ELIGIBILITY_SKIP", None)
        env.pop("MK_PAUSE", None)
        env.update({str(k): str(v) for k, v in (spec.env or {}).items()})
        env["MK_WORKER_ID"] = spec.id
        env["MK_ORCHESTRATED"] = "1"
        if spec.argv and str(spec.argv[0]).endswith(".py"):
            cmd = [sys.executable, "-u", *spec.argv]
        else:
            cmd = list(spec.argv)
        log_fh = handle.log_path.open("ab")
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(self.root), env=env, stdout=log_fh,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        finally:
            log_fh.close()
        handle.proc = proc
        handle.attempts += 1
        handle.state = "running"
        handle.exit_code = None
        handle.started_at = time.time()
        handle.finished_at = None
        handle.last_activity_at = handle.started_at
        self.printer(f"[orchestrator] started {spec.id} pid={proc.pid} attempt={handle.attempts}")

    def _terminate_worker(self, wid: str, grace: float = 8.0) -> None:
        handle = self.handles.get(wid)
        if handle is None or handle.proc is None:
            return
        proc = handle.proc
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
        deadline = time.monotonic() + max(0.2, grace)
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass

    def _terminate_all(self) -> None:
        for wid in list(self.handles):
            self._terminate_worker(wid, grace=self.stop_grace_sec)
        self._reap()
        for handle in self.handles.values():
            if handle.proc is not None:
                continue
            if handle.state in ("running", "restarting"):
                handle.state = "stopped"
        self._save_state()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="orchestration.supervisor")
    ap.add_argument("--root", default=".", help="Campaign working directory (default: cwd)")
    ap.add_argument("--candidate", default="MK-0001")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--send", action="store_true", help="Live submissions (without it workers run without --send)")
    ap.add_argument("--only", default="", help="Comma-separated worker ids to run (default all)")
    ap.add_argument("--state-dir", default="")
    ap.add_argument("--tick", type=float, default=0.5)
    ap.add_argument("--max-seconds", type=float, default=None)
    ap.add_argument("--allow-existing", action="store_true",
                    help="Allow starting even if another runner process is detected (dangerous)")
    ap.add_argument("--reconcile-cmd", default="",
                    help="Override reconciliation worker command (shell-split)")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        import yaml
        cfg = yaml.safe_load((root / args.config).read_text(encoding="utf-8")) or {}
    except Exception:
        cfg = {}
    execution = ExecutionConfig.from_config(cfg)
    reconcile_argv = tuple(shlex.split(args.reconcile_cmd)) if args.reconcile_cmd else None
    workers = build_workers(cfg, candidate=args.candidate, config_path=args.config,
                            send=bool(args.send), targets=execution.targets,
                            reconcile_argv=reconcile_argv)
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if only:
        workers = [w for w in workers if w.id in only]
    if execution.enabled_workers:
        allowed = set(execution.enabled_workers)
        workers = [w for w in workers if w.id in allowed]
    sup = Supervisor(
        root, candidate=args.candidate, config_path=args.config, execution=execution,
        workers=workers, send=bool(args.send),
        state_dir=args.state_dir or None, tick_interval=args.tick,
        max_seconds=args.max_seconds, allow_existing=args.allow_existing,
    )
    return sup.run()


if __name__ == "__main__":
    raise SystemExit(main())
