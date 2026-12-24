"""Managed Chrome discovery / idle-browser hygiene.

Finds Chrome instances that were launched by MK AutoApply (owner ``~/.mk-autoapply-live/user_data``
or candidate ``browser_data`` workspaces), reports RSS/tab/runner state, and can gracefully close
only verified idle managed browsers (0 open pages and no active runner for that profile).
Personal Chrome instances are never touched.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

_CHROME_MAIN = re.compile(r"Google Chrome\.app/Contents/MacOS/Google Chrome(?:\s|$)")
_RUNNER_MARKERS = ("scripts/run.py", "ats_family_worker.py", "portal_batch.py", "orchestration.supervisor", "discover_naukrigulf.py")
_MANAGED_HINTS = ("mk-autoapply-live", "mk-autoapply-data", "mk-autoapply")


@dataclass
class ManagedBrowser:
    candidate: str
    profile_dir: str
    main_pid: int
    port: int | None
    rss_mb: float
    open_tabs: int | None
    runner_active: bool
    idle_eligible: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_ps(ps_output: str | None = None) -> list[tuple[int, int, float, str]]:
    """Return (pid, ppid, rss_mb, command) rows."""

    if ps_output is None:
        try:
            ps_output = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss=,command="], text=True, timeout=6.0)
        except (OSError, subprocess.SubprocessError):
            ps_output = ""
    rows: list[tuple[int, int, float, str]] = []
    for line in (ps_output or "").splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) != 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            rss_mb = float(parts[2]) / 1024.0
        except ValueError:
            continue
        rows.append((pid, ppid, rss_mb, parts[3]))
    return rows


def candidate_for_profile(profile: str) -> str:
    """Map a managed Chrome profile path to its candidate id (or owner)."""

    p = Path(profile)
    parts = [x for x in p.parts]
    if "MK-" in str(p):
        m = re.search(r"(MK-\d{4})", str(p))
        if m:
            return m.group(1)
    if "mk-autoapply-live" in str(p):
        return "MK-0001"
    return "unknown"


def is_managed_profile(profile: str) -> bool:
    low = str(profile).lower()
    return any(hint in low for hint in _MANAGED_HINTS)


def tab_count(port: int | None, *, timeout: float = 2.0) -> int | None:
    if not port:
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/list", timeout=timeout) as resp:  # nosec B310
            targets = json.loads(resp.read().decode("utf-8") or "[]")
        return sum(1 for t in targets if isinstance(t, dict) and t.get("type") == "page")
    except Exception:
        return None


def discover_browsers(
    ps_output: str | None = None,
    *,
    tab_provider: Callable[[int | None], int | None] | None = None,
) -> list[ManagedBrowser]:
    """Discover managed Chrome main processes with their tab/runner state."""

    rows = _parse_ps(ps_output)
    tab_fn = tab_provider or tab_count
    main_procs: dict[str, tuple[int, float, str]] = {}
    for pid, _ppid, rss, cmd in rows:
        if "--user-data-dir=" not in cmd:
            continue
        m = re.search(r"--user-data-dir=(\S+)", cmd)
        if not m:
            continue
        profile = m.group(1).strip().strip('"').strip("'")
        if not is_managed_profile(profile):
            continue
        if _CHROME_MAIN.search(cmd) and profile not in main_procs:
            pm = re.search(r"--remote-debugging-port=(\d+)", cmd)
            main_procs[profile] = (pid, rss, pm.group(1) if pm else "")

    # Sum RSS for the main process + all descendant helpers (Chrome helpers may omit
    # --user-data-dir from their command line, so parentage is the reliable grouping).
    children: dict[int, list[int]] = {}
    rss_by_pid = {pid: rss for pid, _ppid, rss, _cmd in rows}
    for pid, ppid, _rss, _cmd in rows:
        children.setdefault(ppid, []).append(pid)

    def _tree_rss(root_pid: int) -> float:
        total = 0.0
        stack = [root_pid]
        seen: set[int] = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            total += rss_by_pid.get(cur, 0.0)
            stack.extend(children.get(cur, []))
        return total

    rss_by_profile = {profile: _tree_rss(info[0]) for profile, info in main_procs.items()}
    runner_cmds = [
        cmd for _pid, _ppid, _rss, cmd in rows
        if any(marker in cmd for marker in _RUNNER_MARKERS)
    ]

    browsers: list[ManagedBrowser] = []
    for profile, (pid, _rss, port_raw) in sorted(main_procs.items()):
        candidate = candidate_for_profile(profile)
        port = int(port_raw) if port_raw.isdigit() else None
        # A runner is considered active for this profile if its command mentions the candidate,
        # the workspace path, or (for owner) mk-autoapply-live.
        profile_text = str(Path(profile).expanduser().resolve())
        workspace_hint = str(Path(profile_text).parent.parent) if "browser_data" in profile_text else "mk-autoapply-live"
        runner_active = any(
            (candidate in cmd) or (workspace_hint and workspace_hint in cmd)
            or ("mk-autoapply-live" in cmd and candidate == "MK-0001")
            for cmd in runner_cmds
        )
        tabs = tab_fn(port)
        eligible = bool(is_managed_profile(profile) and tabs == 0 and not runner_active)
        browsers.append(
            ManagedBrowser(
                candidate=candidate,
                profile_dir=profile,
                main_pid=pid,
                port=port,
                rss_mb=round(rss_by_profile.get(profile, 0.0), 1),
                open_tabs=tabs,
                runner_active=runner_active,
                idle_eligible=eligible,
            )
        )
    return browsers


def close_idle_browsers(
    browsers: list[ManagedBrowser],
    *,
    apply: bool = False,
    killer: Callable[[int, int], None] | None = None,
    wait_seconds: float = 2.0,
) -> list[dict[str, Any]]:
    """Close verified idle managed browsers (dry-run unless apply=True)."""

    kill_fn = killer or os.kill
    results: list[dict[str, Any]] = []
    for b in browsers:
        if not b.idle_eligible:
            continue
        item = {"candidate": b.candidate, "pid": b.main_pid, "profile": b.profile_dir, "rss_mb": b.rss_mb, "closed": False}
        if apply:
            try:
                kill_fn(b.main_pid, signal.SIGTERM)
                item["closed"] = True
            except (OSError, ProcessLookupError) as exc:
                item["error"] = str(exc)[:80]
        results.append(item)
    if apply and wait_seconds:
        time.sleep(wait_seconds)
    return results


def _parse_ps_text() -> str | None:
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect and close verified idle managed Chrome instances (dry-run by default).")
    ap.add_argument("--apply", action="store_true", help="Send SIGTERM to idle managed Chrome main processes.")
    ap.add_argument("--json", action="store_true", help="JSON output.")
    args = ap.parse_args(argv)

    browsers = discover_browsers()
    closed = close_idle_browsers(browsers, apply=bool(args.apply))
    payload = {
        "managed_browsers": [b.to_dict() for b in browsers],
        "idle_eligible": [b.candidate for b in browsers if b.idle_eligible],
        "closed": closed,
        "total_rss_mb": round(sum(b.rss_mb for b in browsers), 1),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for b in browsers:
            print(
                f"{b.candidate}: pid={b.main_pid} port={b.port} tabs={b.open_tabs} "
                f"runner={b.runner_active} rss={b.rss_mb}MB idle_eligible={b.idle_eligible} {b.profile_dir}"
            )
        for c in closed:
            print(f"{'closed' if c['closed'] else 'would-close'} pid={c['pid']} candidate={c['candidate']} rss={c['rss_mb']}MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
