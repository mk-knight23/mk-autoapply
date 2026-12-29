"""Centralized ownership of managed browser-engine processes.

Every lightweight engine (Lightpanda, Obscura, Moli) runs as a local subprocess bound to
``127.0.0.1`` on a port allocated by this manager. The manager keeps a JSON registry of
owned PIDs (with process start-time tokens to survive PID reuse), refuses candidate CDP ports
9222/9223/9224, and can detect/report orphans that match our engine binaries.

Safety rules:
  * never terminate unrelated Chrome or other user processes — only registered PIDs whose
    command line still matches the recorded executable, and (for orphan cleanup) processes
    whose command line contains a known MK evaluation engine binary path.
  * shutdown is always graceful first (SIGTERM), then forced (SIGKILL) after a grace period.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

DEFAULT_BLOCKED_PORTS = (9222, 9223, 9224)
DEFAULT_ENGINE_DIR = Path.home() / ".mk-autoapply-eval" / "engines"

# Binary names inside the evaluation directory per engine.
ENGINE_BINARIES: dict[str, tuple[str, ...]] = {
    "lightpanda": ("lightpanda-1.0.10", "lightpanda"),
    "obscura": ("obscura",),
    "moli": ("moli",),
}


def engine_dir() -> Path:
    override = os.environ.get("MK_ENGINE_DIR")
    return Path(override).expanduser() if override else DEFAULT_ENGINE_DIR


def resolve_engine_binary(name: str, engine_root: Path | None = None) -> Path | None:
    """Return the first existing executable for an engine under the eval directory."""
    root = Path(engine_root) if engine_root else engine_dir()
    candidates: list[Path] = []
    for rel in ENGINE_BINARIES.get(name, (name,)):
        candidates.append(root / rel)
        candidates.append(root / name / rel)
        candidates.append(root / name / "bin" / rel)
    # obscura/moli tarballs extract nested directories
    for sub in ("obscura", "moli"):
        base = root / sub
        if base.is_dir():
            for rel in ENGINE_BINARIES.get(name, ()):
                candidates.extend(sorted(base.rglob(rel))[:2])
    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand.resolve()
        except OSError:
            continue
    return None


@dataclass
class ManagedProcess:
    name: str
    pid: int
    port: int
    exe: str
    args: list[str] = field(default_factory=list)
    profile_dir: str = ""
    log_path: str = ""
    started_at: float = field(default_factory=time.time)
    start_token: str = ""
    worker: str = ""
    candidate_id: str = ""
    version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _proc_start_token(pid: int) -> str:
    try:
        import psutil

        return f"{psutil.Process(pid).create_time():.2f}"
    except Exception:
        try:
            out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=3)
            return out.stdout.strip()
        except Exception:
            return ""


def _process_cmdline(pid: int) -> str:
    """Best-effort command line for a PID; '' when it cannot be read.

    psutil is optional (not in requirements). Without it, fall back to
    ``/proc/<pid>/cmdline`` (Linux) and then ``ps`` (macOS/Linux). Callers must
    treat an empty result as "cannot verify ownership" and refuse to signal.
    """
    try:
        import psutil

        return " ".join(psutil.Process(pid).cmdline())
    except Exception:
        pass
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        if raw:
            return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        pass
    for flag in ("command=", "args="):
        try:
            out = subprocess.run(["ps", "-o", flag, "-p", str(pid)],
                                 capture_output=True, text=True, timeout=3, check=False)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except Exception:
            continue
    return ""


def _proc_state(pid: int) -> str:
    """Single-letter process state (e.g. 'S', 'Z') or '' when it cannot be read.

    Works without psutil: ``/proc/<pid>/stat`` on Linux, ``ps -o stat=`` elsewhere.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
        fields = stat.rsplit(")", 1)[1].split()
        return fields[0] if fields else ""
    except OSError:
        pass
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=3, check=False)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip().split()[0]
    except Exception:
        pass
    return ""


def _pid_alive(pid: int, start_token: str = "") -> bool:
    try:
        import psutil

        if not psutil.pid_exists(pid):
            return False
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        if start_token:
            token = f"{proc.create_time():.2f}"
            if token != start_token and start_token.replace(".", "", 1).isdigit():
                return False
        return True
    except Exception:
        # No psutil: a zombie (already exited, not yet reaped) is NOT alive.
        if _proc_state(pid).startswith("Z"):
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def process_tree_rss_mb(pid: int) -> float:
    """Aggregate RSS (MB) of a process and its children; 0.0 when unavailable."""
    try:
        import psutil

        proc = psutil.Process(pid)
        total = proc.memory_info().rss
        for child in proc.children(recursive=True):
            try:
                total += child.memory_info().rss
            except Exception:
                continue
        return round(total / (1024 * 1024), 2)
    except Exception:
        return 0.0


def process_tree_cpu_seconds(pid: int) -> float:
    try:
        import psutil

        proc = psutil.Process(pid)
        times = proc.cpu_times()
        total = times.user + times.system
        for child in proc.children(recursive=True):
            try:
                ct = child.cpu_times()
                total += ct.user + ct.system
            except Exception:
                continue
        return round(total, 3)
    except Exception:
        return 0.0


class BrowserProcessManager:
    """Registry of engine subprocesses owned by MK AutoApply."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        blocked_ports: Iterable[int] = DEFAULT_BLOCKED_PORTS,
        port_range: tuple[int, int] = (9300, 9900),
    ):
        self.root = Path(root) if root else Path.home() / ".mk-autoapply-eval" / "run"
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.root / "processes.json"
        self.blocked_ports = {int(p) for p in blocked_ports}
        self.port_range = (int(port_range[0]), int(port_range[1]))
        self._lock_path = self.root / "processes.lock"

    # -- locking -------------------------------------------------------------------
    def _acquire_lock(self, timeout: float = 5.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                fd = os.open(str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return True
            except FileExistsError:
                try:
                    if time.time() - self._lock_path.stat().st_mtime > 30:
                        self._lock_path.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(0.05)
        return False

    def _release_lock(self) -> None:
        try:
            self._lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    # -- registry ------------------------------------------------------------------
    def _read(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _write(self, rows: list[dict[str, Any]]) -> None:
        tmp = self.registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rows, indent=2), encoding="utf-8")
        tmp.replace(self.registry_path)

    def _mutate(self, fn: Any) -> Any:
        if not self._acquire_lock():
            raise TimeoutError("could not acquire process registry lock")
        try:
            rows = self._read()
            changed, result = fn(rows)
            if changed:
                self._write(rows)
            return result
        finally:
            self._release_lock()

    # -- ports ---------------------------------------------------------------------
    def _port_is_free(self, port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return True
            except OSError:
                return False

    def allocate_port(self, *, reserve: str = "") -> int:
        """Allocate a free managed port; atomically reserves it when ``reserve`` is set.

        Reservation prevents two concurrent workers from being handed the same port (the
        read-then-bind race otherwise shows up as ``Address already in use`` in worker pools).
        """
        def mutate(rows: list[dict[str, Any]]):
            now = time.time()
            used: set[int] = set()
            for r in rows:
                pid = int(r.get("pid", 0))
                if pid and _pid_alive(pid, str(r.get("start_token", ""))):
                    used.add(int(r.get("port", 0)))
                elif r.get("reserved") and now - float(r.get("reserved_at", 0)) < 30:
                    used.add(int(r.get("port", 0)))
            for port in range(self.port_range[0], self.port_range[1]):
                if port in self.blocked_ports or port in used:
                    continue
                if self._port_is_free(port):
                    if reserve:
                        rows.append({"reserved": True, "reserved_at": now, "name": reserve, "port": port, "pid": 0})
                        return True, port
                    return False, port
            raise RuntimeError("no free managed port available")

        return self._mutate(mutate)

    # -- registration --------------------------------------------------------------
    def register(self, proc: ManagedProcess) -> None:
        if proc.port in self.blocked_ports:
            raise ValueError(f"port {proc.port} is reserved for candidate Chrome profiles")
        if not proc.start_token:
            proc.start_token = _proc_start_token(proc.pid)

        def mutate(rows: list[dict[str, Any]]):
            rows[:] = [
                r for r in rows
                if int(r.get("pid", 0)) != proc.pid
                and not (r.get("reserved") and int(r.get("port", 0)) == proc.port)
            ]
            rows.append(proc.to_dict())
            return True, None

        self._mutate(mutate)

    def unregister(self, pid: int) -> None:
        def mutate(rows: list[dict[str, Any]]):
            before = len(rows)
            rows[:] = [r for r in rows if int(r.get("pid", 0)) != pid]
            return (len(rows) != before), None

        self._mutate(mutate)

    def list_processes(self, *, prune_dead: bool = True) -> list[ManagedProcess]:
        rows = self._read()
        live: list[ManagedProcess] = []
        stale: list[dict[str, Any]] = []
        now = time.time()
        for row in rows:
            if row.get("reserved"):
                if now - float(row.get("reserved_at", 0)) >= 30:
                    stale.append(row)
                continue
            pid = int(row.get("pid", 0))
            if pid and _pid_alive(pid, str(row.get("start_token", ""))):
                live.append(ManagedProcess(**{k: row[k] for k in ManagedProcess.__dataclass_fields__ if k in row}))
            else:
                stale.append(row)
        if stale and prune_dead:
            dead_pids = {int(s.get("pid", 0)) for s in stale}

            def mutate(rows_):
                before = len(rows_)
                rows_[:] = [r for r in rows_ if int(r.get("pid", 0)) not in dead_pids]
                return (len(rows_) != before), None

            self._mutate(mutate)
        return live

    # -- lifecycle -----------------------------------------------------------------
    def spawn(
        self,
        *,
        name: str,
        exe: str | Path,
        args: list[str],
        port: int,
        profile_dir: str | Path = "",
        log_path: str | Path = "",
        worker: str = "",
        candidate_id: str = "",
        version: str = "",
        env: dict[str, str] | None = None,
        ready_timeout: float = 15.0,
    ) -> tuple[ManagedProcess, Any]:
        """Start a managed engine process and wait until its CDP endpoint answers."""
        exe_path = Path(exe)
        log = Path(log_path) if log_path else self.root / f"{name}-{port}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        full_env = dict(os.environ)
        if env:
            full_env.update(env)
        cmd = [str(exe_path), *args]
        with open(log, "ab") as log_fh:
            proc = subprocess.Popen(
                cmd,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=full_env,
                start_new_session=True,
            )
        managed = ManagedProcess(
            name=name,
            pid=proc.pid,
            port=port,
            exe=str(exe_path),
            args=list(args),
            profile_dir=str(profile_dir),
            log_path=str(log),
            started_at=time.time(),
            worker=worker,
            candidate_id=candidate_id,
            version=version,
        )
        self.register(managed)
        deadline = time.time() + ready_timeout
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            if self._cdp_ready(port):
                ready = True
                break
            time.sleep(0.1)
        if not ready:
            self.shutdown(managed)
            tail = ""
            try:
                tail = log.read_text(errors="replace")[-600:]
            except OSError:
                pass
            raise RuntimeError(f"{name} did not expose CDP on port {port} within {ready_timeout}s: {tail}")
        return managed, proc

    @staticmethod
    def _cdp_ready(port: int) -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=0.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    def shutdown(self, managed: ManagedProcess, grace: float = 4.0) -> dict[str, Any]:
        """Gracefully terminate a managed process; never touches unowned PIDs."""
        pid = int(managed.pid)
        result = {"pid": pid, "name": managed.name, "graceful": False, "killed": False, "survived": False}
        if not _pid_alive(pid, managed.start_token):
            self.unregister(pid)
            return result
        # Verify it's still the same binary before signaling. Fail CLOSED: if the
        # command line cannot be read at all, an unverified PID is never signalled.
        cmdline = _process_cmdline(pid)
        if not cmdline:
            self.unregister(pid)
            result["reason"] = "exe_unverifiable_not_signaled"
            return result
        if Path(managed.exe).name not in cmdline:
            self.unregister(pid)
            result["reason"] = "exe_mismatch_not_signaled"
            return result
        try:
            os.kill(pid, 15)
            deadline = time.time() + grace
            while time.time() < deadline:
                if not _pid_alive(pid, managed.start_token):
                    result["graceful"] = True
                    break
                time.sleep(0.1)
            if not result["graceful"]:
                os.kill(pid, 9) if hasattr(os, "kill") else os.kill(pid, 9)
                time.sleep(0.3)
                result["killed"] = True
        except ProcessLookupError:
            result["graceful"] = True
        except Exception as exc:  # noqa: BLE001
            result["error"] = str(exc)
        survived = _pid_alive(pid, managed.start_token)
        result["survived"] = survived
        if not survived:
            self.unregister(pid)
        return result

    def shutdown_all(self) -> list[dict[str, Any]]:
        return [self.shutdown(p) for p in self.list_processes()]

    # -- orphan inspection ---------------------------------------------------------
    def find_orphans(self, engine_root: str | Path | None = None) -> list[dict[str, Any]]:
        """Processes running our engine binaries that are NOT in the registry."""
        root = Path(engine_root) if engine_root else engine_dir()
        root_str = str(root.resolve()) if root.exists() else str(root)
        managed_pids = {int(r.get("pid", 0)) for r in self._read()}
        orphans: list[dict[str, Any]] = []
        try:
            import psutil

            for proc in psutil.process_iter(["pid", "cmdline", "name"]):
                try:
                    cmdline = " ".join(proc.info.get("cmdline") or [])
                except Exception:
                    continue
                if not cmdline:
                    continue
                if root_str in cmdline and proc.info["pid"] not in managed_pids and proc.info["pid"] != os.getpid():
                    if any(b in cmdline for b in ("lightpanda", "obscura", "moli")):
                        orphans.append({"pid": proc.info["pid"], "cmdline": cmdline[:300]})
        except Exception:
            pass
        return orphans

    def health(self, managed: ManagedProcess) -> dict[str, Any]:
        alive = _pid_alive(managed.pid, managed.start_token)
        return {
            "name": managed.name,
            "pid": managed.pid,
            "port": managed.port,
            "alive": alive,
            "cdp_ready": alive and self._cdp_ready(managed.port),
            "rss_mb": process_tree_rss_mb(managed.pid) if alive else 0.0,
            "cpu_seconds": process_tree_cpu_seconds(managed.pid) if alive else 0.0,
            "age_sec": round(time.time() - managed.started_at, 1),
        }
