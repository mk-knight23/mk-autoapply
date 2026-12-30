"""Authoritative browser-profile registry for isolated multi-candidate Chrome.

One row per candidate in ``registry.sqlite`` table ``browser_profiles`` binds a
candidate to exactly one persistent user-data directory and exactly one CDP port,
and records the live process / identity / health facts about it.

The registry is deliberately *fail-closed*:

* a non-owner candidate may never use the owner default port 9222;
* two candidates may never publish the same port or the same user-data directory;
* a user-data directory may not resolve through a symlink to another candidate's
  directory or to a personal Chrome profile;
* a recorded PID is only trusted when the live process still matches the port and
  the user-data directory (a stale PID is reported, never guessed at);
* an authenticated account that does not belong to the candidate is a finding, not
  a warning.

Nothing in this module launches or closes a browser: it only inspects, records and
reports. Launch/stop live in ``core.common.browser`` and ``scripts/ops/browser_ops.py``.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

OWNER_CANDIDATE_ID = "MK-0001"
OWNER_CDP_PORT = 9222
CDP_HOST = "127.0.0.1"

PROFILE_COLORS = {
    "MK-0001": "graphite",
    "MK-0002": "blue",
    "MK-0003": "green",
    "MK-0004": "gold",
    "MK-0005": "red",
}

# Finding severities.  ``block`` findings stop attach/submission for that candidate;
# ``warn`` findings are recorded and surfaced but do not stop other candidates.
BLOCK = "block"
WARN = "warn"

_SEVERITY = {
    "duplicate_port": BLOCK,
    "duplicate_user_data_dir": BLOCK,
    "non_owner_default_port": BLOCK,
    "owner_profile_conflict": BLOCK,
    "user_data_symlink": BLOCK,
    "user_data_outside_workspace": BLOCK,
    "user_data_dir_missing": BLOCK,
    "browser_executable_missing": BLOCK,
    "cdp_owned_by_other_profile": BLOCK,
    "pid_process_mismatch": BLOCK,
    "account_mismatch": BLOCK,
    "shared_authenticated_account": BLOCK,
    "suspended": BLOCK,
    "pid_stale": WARN,
    "browser_not_running": WARN,
    "identity_unverified": WARN,
    "port_unassigned": BLOCK,
}

_COLUMNS = (
    "candidate_id", "candidate_name", "browser_engine", "browser_mode",
    "browser_executable", "user_data_directory", "cdp_host", "cdp_port",
    "browser_pid", "process_start_time", "profile_color", "profile_label",
    "browser_status", "authentication_status", "verified_account_identity",
    "last_identity_check", "last_activity", "last_healthy_at", "current_task",
    "open_tabs", "memory_usage_mb", "restart_count", "failure_count",
    "execution_lock", "suspended", "last_error", "updated_at",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


# --------------------------------------------------------------------------- ps parsing
def _ps_raw() -> str:
    try:
        return subprocess.check_output(
            ["ps", "-axww", "-o", "pid=,ppid=,rss=,command="], text=True, timeout=8.0
        )
    except (OSError, subprocess.SubprocessError):
        return ""


_PORT_RE = re.compile(r"(?:^|\s)--remote-debugging-port=(\d+)(?=\s|$)")
_UDD_RE = re.compile(r"(?:^|\s)--user-data-dir=(.+?)(?=\s+--|$)")


def parse_ps(ps_text: str | None = None) -> dict[str, Any]:
    """Return ``{processes: {pid: {...}}, chrome_by_port: {port: pid}, by_profile: {realpath: pid}}``."""
    text = _ps_raw() if ps_text is None else ps_text
    processes: dict[int, dict[str, Any]] = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid, ppid, rss_kb = int(parts[0]), int(parts[1]), float(parts[2])
        except ValueError:
            continue
        processes[pid] = {"pid": pid, "ppid": ppid, "rss_mb": rss_kb / 1024.0, "command": parts[3]}
        if "--user-data-dir=" in parts[3]:
            udd_m = _UDD_RE.search(parts[3])
            if udd_m:
                processes[pid]["user_data_dir"] = udd_m.group(1).strip().strip('"').strip("'")
    chrome_by_port: dict[int, int] = {}
    by_profile: dict[str, int] = {}
    for pid, row in processes.items():
        cmd = row["command"]
        prof = str(row.get("user_data_dir") or "")
        if prof:
            try:
                by_profile.setdefault(str(Path(prof).resolve()), pid)
            except OSError:
                pass
        if "--remote-debugging-port=" not in cmd:
            continue
        port_m = _PORT_RE.search(cmd)
        if not port_m:
            continue
        port = int(port_m.group(1))
        row["cdp_port"] = port
        chrome_by_port.setdefault(port, pid)
    return {"processes": processes, "chrome_by_port": chrome_by_port, "by_profile": by_profile}


def process_tree(ps: dict[str, Any], root_pid: int) -> list[int]:
    """Return every PID in the process tree rooted at ``root_pid`` (inclusive)."""
    processes = ps.get("processes") or {}
    children: dict[int, list[int]] = {}
    for pid, row in processes.items():
        children.setdefault(int(row["ppid"]), []).append(pid)
    seen: list[int] = []
    stack = [int(root_pid)]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.append(pid)
        stack.extend(children.get(pid, []))
    return seen


def tree_memory_mb(ps: dict[str, Any], root_pid: int) -> float:
    """Summed RSS (MB) of the full process tree — not just the main Chrome process."""
    processes = ps.get("processes") or {}
    return round(sum(float(processes[p]["rss_mb"]) for p in process_tree(ps, root_pid) if p in processes), 1)


def process_start_time(pid: int) -> str:
    """Launch time of ``pid`` as reported by ``ps -o lstart=`` ('' when unavailable)."""
    try:
        out = subprocess.check_output(["ps", "-o", "lstart=", "-p", str(int(pid))], text=True, timeout=3.0)
        return out.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


def cdp_version(port: int, host: str = CDP_HOST, timeout: float = 0.8) -> dict[str, Any] | None:
    """Return ``/json/version`` payload for a loopback CDP endpoint, or None when down."""
    import urllib.error
    import urllib.request

    if host not in ("127.0.0.1", "localhost", "::1"):
        return None  # debugging endpoints stay loopback-only
    try:
        with urllib.request.urlopen(f"http://{host}:{int(port)}/json/version", timeout=timeout) as resp:  # nosec B310
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8") or "{}")
            return data if isinstance(data, dict) else None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return None


def cdp_pages(port: int, host: str = CDP_HOST, timeout: float = 1.0) -> list[dict[str, Any]]:
    """List CDP page targets (url/title) for ``port``; [] when unreachable."""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://{host}:{int(port)}/json/list", timeout=timeout) as resp:  # nosec B310
            data = json.loads(resp.read().decode("utf-8") or "[]")
        return [t for t in data if isinstance(t, dict) and t.get("type") == "page"]
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return []


# --------------------------------------------------------------------------- schema
def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS browser_profiles (
            candidate_id TEXT PRIMARY KEY,
            candidate_name TEXT NOT NULL DEFAULT '',
            browser_engine TEXT NOT NULL DEFAULT 'chrome_cdp',
            browser_mode TEXT NOT NULL DEFAULT 'cdp_attached',
            browser_executable TEXT NOT NULL DEFAULT '',
            user_data_directory TEXT NOT NULL DEFAULT '',
            cdp_host TEXT NOT NULL DEFAULT '127.0.0.1',
            cdp_port INTEGER NOT NULL DEFAULT 0,
            browser_pid INTEGER DEFAULT NULL,
            process_start_time TEXT NOT NULL DEFAULT '',
            profile_color TEXT NOT NULL DEFAULT '',
            profile_label TEXT NOT NULL DEFAULT '',
            browser_status TEXT NOT NULL DEFAULT 'unknown',
            authentication_status TEXT NOT NULL DEFAULT 'unverified',
            verified_account_identity TEXT NOT NULL DEFAULT '',
            last_identity_check TEXT NOT NULL DEFAULT '',
            last_activity TEXT NOT NULL DEFAULT '',
            last_healthy_at TEXT NOT NULL DEFAULT '',
            current_task TEXT NOT NULL DEFAULT '',
            open_tabs INTEGER NOT NULL DEFAULT 0,
            memory_usage_mb REAL NOT NULL DEFAULT 0,
            restart_count INTEGER NOT NULL DEFAULT 0,
            failure_count INTEGER NOT NULL DEFAULT 0,
            execution_lock TEXT NOT NULL DEFAULT '',
            suspended INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_browser_profiles_port ON browser_profiles(cdp_port) WHERE cdp_port > 0"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_browser_profiles_udd ON browser_profiles(user_data_directory) "
        "WHERE user_data_directory != ''"
    )


@dataclass
class Finding:
    candidate_id: str
    code: str
    detail: str = ""
    severity: str = WARN

    @property
    def blocks(self) -> bool:
        return self.severity == BLOCK

    def to_dict(self) -> dict[str, str]:
        return {
            "candidate_id": self.candidate_id,
            "code": self.code,
            "detail": self.detail,
            "severity": self.severity,
        }


class ProfileRegistryError(RuntimeError):
    """Raised when a browser assignment would be unsafe (fail closed)."""

    def __init__(self, message: str, findings: Iterable[Finding] | None = None):
        super().__init__(message)
        self.findings = list(findings or [])


# --------------------------------------------------------------------------- registry
class BrowserProfileRegistry:
    """Read/write the authoritative ``browser_profiles`` table for one data root."""

    def __init__(self, data_dir: Path | str, *, db_path: Path | str | None = None):
        self.data_dir = Path(data_dir).resolve()
        self.db_path = Path(db_path).resolve() if db_path else self.data_dir / "registry.sqlite"

    # -- connection ---------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        ensure_schema(conn)
        return conn

    # -- reads --------------------------------------------------------------
    def rows(self) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM browser_profiles ORDER BY candidate_id").fetchall()
        return [dict(r) for r in rows]

    def get(self, candidate_id: str) -> dict[str, Any] | None:
        if not self.db_path.is_file():
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM browser_profiles WHERE candidate_id = ?", (str(candidate_id).upper(),)
            ).fetchone()
        return dict(row) if row else None

    # -- writes -------------------------------------------------------------
    def upsert(self, candidate_id: str, **fields: Any) -> dict[str, Any]:
        cid = str(candidate_id).upper()
        allowed = {k: v for k, v in fields.items() if k in _COLUMNS and k != "candidate_id"}
        allowed.setdefault("updated_at", _now())
        with self._connect() as conn:
            existing = conn.execute("SELECT 1 FROM browser_profiles WHERE candidate_id = ?", (cid,)).fetchone()
            if existing:
                sets = ", ".join(f"{k} = ?" for k in allowed)
                conn.execute(f"UPDATE browser_profiles SET {sets} WHERE candidate_id = ?", (*allowed.values(), cid))
            else:
                allowed["candidate_id"] = cid
                cols = ", ".join(allowed)
                marks = ", ".join("?" for _ in allowed)
                conn.execute(f"INSERT INTO browser_profiles ({cols}) VALUES ({marks})", tuple(allowed.values()))
        return self.get(cid) or {}

    def record_identity(self, candidate_id: str, *, status: str, account: str = "", source: str = "") -> dict[str, Any]:
        """Record the last verified authenticated account for a candidate's browser."""
        return self.upsert(
            candidate_id,
            authentication_status=str(status),
            verified_account_identity=str(account or ""),
            last_identity_check=_now(),
            last_error="" if status in ("authenticated", "sign_in_required") else f"{status}:{source}"[:200],
        )

    def record_runtime(self, candidate_id: str, **runtime: Any) -> dict[str, Any]:
        """Record process/runtime facts (pid, memory, tabs, status, task, error)."""
        mapping = {
            "pid": "browser_pid",
            "start_time": "process_start_time",
            "status": "browser_status",
            "tabs": "open_tabs",
            "memory_mb": "memory_usage_mb",
            "task": "current_task",
            "error": "last_error",
        }
        fields = {mapping.get(k, k): v for k, v in runtime.items() if mapping.get(k, k) in _COLUMNS}
        if fields.get("browser_status") == "running":
            fields.setdefault("last_healthy_at", _now())
        if "task" in runtime:
            fields["last_activity"] = _now()
        return self.upsert(candidate_id, **fields)

    def bump(self, candidate_id: str, **counters: Any) -> dict[str, Any]:
        row = self.get(candidate_id) or {}
        fields: dict[str, Any] = {}
        for name in ("restart_count", "failure_count"):
            if counters.get(name):
                fields[name] = int(row.get(name) or 0) + int(counters[name])
        return self.upsert(candidate_id, **fields) if fields else row

    # -- sync from the candidate registry -----------------------------------
    def sync(self, *, include_legacy_owner: bool = True, legacy_root: Path | str | None = None) -> list[dict[str, Any]]:
        """Create/refresh one browser_profiles row per registered candidate.

        Existing runtime/identity fields are preserved; assignment fields (port,
        directory, executable, colour) come from the candidate registry + workspace.
        """
        candidates: list[dict[str, Any]] = []
        if self.db_path.is_file():
            with self._connect() as conn:
                try:
                    rows = conn.execute(
                        "SELECT candidate_id, full_name, cdp_port, is_owner, workspace_path, status FROM candidates"
                    ).fetchall()
                    candidates = [dict(r) for r in rows]
                except sqlite3.Error:
                    candidates = []
        for cand in candidates:
            cid = str(cand["candidate_id"]).upper()
            ws = Path(cand.get("workspace_path") or (self.data_dir / "candidates" / cid))
            prof_meta = _safe_json(ws / "browser_profile.json")
            existing = self.get(cid) or {}
            port = int(cand.get("cdp_port") or 0)
            fields: dict[str, Any] = {
                "candidate_name": str(cand.get("full_name") or existing.get("candidate_name") or ""),
                "browser_engine": str(prof_meta.get("browserEngine") or existing.get("browser_engine") or "chrome_cdp"),
                "browser_mode": str(prof_meta.get("browserMode") or existing.get("browser_mode") or "cdp_attached"),
                "browser_executable": str(prof_meta.get("browserExecutable") or existing.get("browser_executable") or ""),
                "user_data_directory": str((ws / "browser_data").resolve()),
                "cdp_host": CDP_HOST,
                "cdp_port": port,
                "profile_color": str(existing.get("profile_color") or PROFILE_COLORS.get(cid, "")),
                "profile_label": str(existing.get("profile_label") or cid),
            }
            existing_suspended = int(existing.get("suspended") or 0)
            self.upsert(cid, **fields)
            if existing.get("suspended") is not None and int(existing.get("suspended") or 0) != existing_suspended:
                self.upsert(cid, suspended=existing_suspended)

        if include_legacy_owner:
            legacy = Path(legacy_root or (Path.home() / ".mk-autoapply-live")).resolve()
            if (legacy / "profile.json").is_file():
                existing_owner = self.get(OWNER_CANDIDATE_ID) or {}
                existing_owner_suspended = existing_owner.get("suspended")
                self.upsert(
                    OWNER_CANDIDATE_ID,
                    candidate_name=str(existing_owner.get("candidate_name") or "Musharraf Kazi"),
                    browser_engine="chrome_cdp",
                    browser_mode="cdp_attached",
                    user_data_directory=str((legacy / "user_data").resolve()),
                    cdp_host=CDP_HOST,
                    cdp_port=OWNER_CDP_PORT,
                    profile_color="graphite",
                    profile_label=OWNER_CANDIDATE_ID,
                    suspended=1 if existing_owner_suspended is None else int(existing_owner_suspended),
                    current_task="excluded_from_campaign",
                )
        return self.rows()

    # -- live probing + validation ------------------------------------------
    def validate_all(self, *, ps_text: str | None = None) -> dict[str, list[Finding]]:
        """Validate every registered browser profile against the live process table."""
        rows = self.rows()
        ps = parse_ps(ps_text)
        findings: dict[str, list[Finding]] = {r["candidate_id"]: [] for r in rows}

        def add(cid: str, code: str, detail: str = "") -> None:
            findings.setdefault(cid, []).append(Finding(cid, code, detail, _SEVERITY.get(code, WARN)))

        by_port: dict[int, list[str]] = {}
        by_dir: dict[str, list[str]] = {}
        by_account: dict[str, list[str]] = {}
        for row in rows:
            cid = row["candidate_id"]
            port = int(row.get("cdp_port") or 0)
            udd = str(row.get("user_data_directory") or "")
            if port:
                by_port.setdefault(port, []).append(cid)
            if udd:
                by_dir.setdefault(str(Path(udd).resolve()), []).append(cid)
            acct = str(row.get("verified_account_identity") or "").strip().lower()
            if acct and str(row.get("authentication_status") or "") in ("authenticated", "verified"):
                by_account.setdefault(acct, []).append(cid)

        for row in rows:
            cid = row["candidate_id"]
            is_owner = cid == OWNER_CANDIDATE_ID
            port = int(row.get("cdp_port") or 0)
            udd = str(row.get("user_data_directory") or "")
            if not port:
                add(cid, "port_unassigned")
            elif not is_owner and port == OWNER_CDP_PORT:
                add(cid, "non_owner_default_port", f"port {port} is reserved for {OWNER_CANDIDATE_ID}")
            if port and len(by_port.get(port, [])) > 1:
                add(cid, "duplicate_port", f"port {port} shared by {sorted(by_port[port])}")
            if not udd:
                add(cid, "user_data_dir_missing", "no user-data directory recorded")
            else:
                p = Path(udd)
                if len(by_dir.get(str(p.resolve()), [])) > 1:
                    add(cid, "duplicate_user_data_dir", f"{p} shared by {sorted(by_dir[str(p.resolve())])}")
                if p.is_symlink():
                    add(cid, "user_data_symlink", f"{p} is a symlink to {p.resolve()}")
                else:
                    # a symlinked ancestor is an escape hatch too
                    cur = p
                    while cur != cur.parent:
                        if cur.is_symlink():
                            add(cid, "user_data_symlink", f"ancestor {cur} is a symlink")
                            break
                        cur = cur.parent
                if not is_owner and not p.exists():
                    add(cid, "user_data_dir_missing", f"{p} does not exist")
                if is_owner and p.parent == Path.home() / "Library":
                    add(cid, "owner_profile_conflict", "personal Chrome profile directory")
            exe = str(row.get("browser_executable") or "").strip()
            if exe and not Path(exe).exists():
                add(cid, "browser_executable_missing", exe)
            acct = str(row.get("verified_account_identity") or "").strip().lower()
            if acct and len(by_account.get(acct, [])) > 1:
                add(cid, "shared_authenticated_account", f"{acct} authenticated in {sorted(by_account[acct])}")
            if int(row.get("suspended") or 0):
                add(cid, "suspended", "candidate browser suspended")
            if row.get("authentication_status") in ("account_mismatch", "mismatch"):
                add(cid, "account_mismatch", f"signed in as {row.get('verified_account_identity') or '?'}")

            # live process checks
            live_pid = ps["chrome_by_port"].get(port) if port else None
            row_pid = row.get("browser_pid")
            if row_pid and not pid_alive(int(row_pid)):
                add(cid, "pid_stale", f"recorded pid {row_pid} is not running")
            elif row_pid and live_pid and int(row_pid) != int(live_pid):
                add(cid, "pid_process_mismatch", f"recorded pid {row_pid}, live port {port} pid {live_pid}")
            if live_pid:
                live = ps["processes"].get(live_pid, {})
                live_udd = str(live.get("user_data_dir") or "")
                if udd and live_udd:
                    try:
                        if str(Path(live_udd).resolve()) != str(Path(udd).resolve()):
                            add(cid, "cdp_owned_by_other_profile", f"port {port} runs {live_udd}")
                    except OSError:
                        add(cid, "cdp_owned_by_other_profile", f"port {port} profile unverifiable")
            elif not int(row.get("suspended") or 0):
                add(cid, "browser_not_running", f"no Chrome on port {port}")
        return findings

    def refresh_runtime(self, *, ps_text: str | None = None) -> dict[str, dict[str, Any]]:
        """Update browser_status / pid / memory / tabs for every row from live probes."""
        ps = parse_ps(ps_text)
        out: dict[str, dict[str, Any]] = {}
        for row in self.rows():
            cid = row["candidate_id"]
            port = int(row.get("cdp_port") or 0)
            live_pid = ps["chrome_by_port"].get(port)
            udd = str(row.get("user_data_directory") or "")
            owned = False
            if live_pid:
                live_udd = str(ps["processes"].get(live_pid, {}).get("user_data_dir") or "")
                try:
                    owned = bool(udd) and bool(live_udd) and Path(live_udd).resolve() == Path(udd).resolve()
                except OSError:
                    owned = False
            if live_pid and owned:
                version = cdp_version(port)
                pages = cdp_pages(port)
                fields = {
                    "browser_pid": int(live_pid),
                    "process_start_time": process_start_time(int(live_pid)),
                    "browser_status": "running" if version else "unresponsive",
                    "memory_usage_mb": tree_memory_mb(ps, int(live_pid)),
                    "open_tabs": len(pages),
                    "last_healthy_at": _now() if version else row.get("last_healthy_at") or "",
                    "last_error": "" if version else f"cdp_unresponsive:{port}",
                }
            elif live_pid and not owned:
                fields = {
                    "browser_status": "port_owned_by_other_profile",
                    "last_error": f"port {port} owned by another profile",
                }
            else:
                fields = {
                    "browser_pid": None,
                    "browser_status": "suspended" if int(row.get("suspended") or 0) else "stopped",
                    "memory_usage_mb": 0.0,
                    "open_tabs": 0,
                }
            updated = self.upsert(cid, **fields)
            out[cid] = updated
        return out

    # -- guards --------------------------------------------------------------
    def blocking_findings(self, candidate_id: str, *, ps_text: str | None = None) -> list[Finding]:
        cid = str(candidate_id).upper()
        return [f for f in self.validate_all(ps_text=ps_text).get(cid, []) if f.blocks]

    def assert_safe(self, candidate_id: str, *, ps_text: str | None = None) -> dict[str, Any]:
        """Return the candidate's row or raise ``ProfileRegistryError`` on any blocking finding."""
        cid = str(candidate_id).upper()
        row = self.get(cid)
        if row is None:
            raise ProfileRegistryError(f"No browser profile registered for {cid}")
        blocking = self.blocking_findings(cid, ps_text=ps_text)
        if blocking:
            raise ProfileRegistryError(
                f"Unsafe browser assignment for {cid}: " + ", ".join(f.code for f in blocking), blocking
            )
        return row

    # -- execution lock (one apply worker per candidate) ---------------------
    def lock_path(self, candidate_id: str) -> Path:
        return self.data_dir / "logs" / "browser" / "locks" / f"{str(candidate_id).upper()}.lock"

    def acquire_execution_lock(self, candidate_id: str, *, purpose: str = "apply") -> tuple[bool, str]:
        """Take the per-candidate execution lock (O_EXCL). Returns (acquired, owner)."""
        path = self.lock_path(candidate_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"candidate_id": str(candidate_id).upper(), "pid": os.getpid(), "purpose": purpose, "at": _now()})
        for _ in range(2):
            try:
                fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(fd, payload.encode("utf-8"))
                os.close(fd)
                return True, "acquired"
            except FileExistsError:
                try:
                    info = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    info = {}
                owner_pid = info.get("pid")
                if owner_pid and not pid_alive(int(owner_pid)):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue
                return False, f"held_by_pid_{owner_pid}_{info.get('purpose', '')}"
        return False, "lock_contention"

    def release_execution_lock(self, candidate_id: str, *, only_pid: int | None = None) -> bool:
        path = self.lock_path(candidate_id)
        if not path.exists():
            return False
        if only_pid is not None:
            try:
                info = json.loads(path.read_text(encoding="utf-8"))
                if int(info.get("pid") or 0) != int(only_pid):
                    return False
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                pass
        try:
            path.unlink()
            return True
        except OSError:
            return False


def assert_port_allowed_for_candidate(candidate_id: str, port: int | None) -> None:
    """Fail closed when a non-owner candidate is pointed at the owner default port."""
    cid = str(candidate_id or "").upper()
    if port is None:
        raise ProfileRegistryError(f"{cid}: CDP port is required (no implicit default)")
    if int(port) == OWNER_CDP_PORT and cid != OWNER_CANDIDATE_ID:
        raise ProfileRegistryError(
            f"{cid}: refusing owner default CDP port {OWNER_CDP_PORT}; use the candidate's own assigned port"
        )


def resolve_profile_dir_for_port(port: int, *, ps_text: str | None = None) -> tuple[int, str] | None:
    """Return ``(pid, user_data_dir)`` of the Chrome process listening on ``port``."""
    ps = parse_ps(ps_text)
    pid = ps["chrome_by_port"].get(int(port))
    if not pid:
        return None
    return pid, str(ps["processes"].get(pid, {}).get("user_data_dir") or "")


def default_browser_executable() -> str:
    for path in (
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ):
        if path.exists():
            return str(path)
    return ""
