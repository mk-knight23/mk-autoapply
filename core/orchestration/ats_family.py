"""Per-family ATS worker: scrape public boards for one ATS family, then apply.

Greenhouse, Lever and Ashby are independent worker processes. Each one scouts
its own employer boards into the shared overflow queue (cross-process locked),
then runs the ATS apply pass filtered to its own family with a per-family lock.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

FAMILY_HOST_MARKERS = {
    "greenhouse": ("greenhouse.io", "greenhouse.com", "mygreenhouse"),
    "lever": ("lever.co", "lever.com", "jobs.lever"),
    "ashby": ("ashbyhq.com", "ashby"),
    "workable": ("workable.com",),
    "teamtailor": ("teamtailor.com",),
    "smartrecruiters": ("smartrecruiters.com",),
    "recruitee": ("recruitee.com",),
    "jazzhr": ("applytojob.com", "jazzhr.com"),
    "breezy": ("breezy.hr",),
    "bamboohr": ("bamboohr.com",),
    "secondary": (
        "workable.com", "teamtailor.com", "smartrecruiters.com",
        "bamboohr.com", "applytojob.com", "jazzhr.com", "personio.",
        "recruitee.com", "breezy.hr", "jobvite.com",
    ),
}


def family_from_url(url: str) -> str:
    host = (urlsplit(str(url or "")).hostname or "").lower()
    for family, markers in FAMILY_HOST_MARKERS.items():
        if any(m in host for m in markers):
            return family
    return ""


def _row_family(row: dict[str, Any]) -> str:
    platform = str(row.get("platform") or "").strip().lower()
    if platform == "ats":
        return family_from_url(str(row.get("url") or ""))
    return platform


def submitted_today_for_family(
    ledger_path: str | Path, family: str, *, today: str | None = None
) -> int:
    target = Path(ledger_path)
    if not target.exists():
        return 0
    day = today or date.today().isoformat()
    count = 0
    with target.open("r", encoding="utf-8", newline="", errors="replace") as fh:
        for row in csv.DictReader(fh):
            if not (row.get("timestamp") or "").startswith(day):
                continue
            if (row.get("status") or "").strip().lower() != "submitted":
                continue
            if _row_family(row) == family:
                count += 1
    return count


def build_apply_command(
    *,
    family: str,
    config_path: str,
    candidate: str,
    remaining: int | None,
    send: bool,
    python_exe: str | None = None,
) -> list[str]:
    cmd = [
        python_exe or sys.executable, "-u", "scripts/run.py",
        "--platform", "ats", "--ats-family", family,
        "--config", str(config_path), "--candidate", candidate,
    ]
    if send:
        cmd.append("--send")
    if remaining is not None:
        cmd.extend(["--target-sent", str(int(remaining))])
    return cmd


def run_family_worker(
    *,
    family: str,
    config_path: str = "config.yaml",
    candidate: str = "MK-0001",
    ledger_path: str | Path = "applications.csv",
    queue_path: str | Path = "queue/ats_overflow.jsonl",
    target_sent: int | None = None,
    send: bool = False,
    scrape_max: int = 300,
    idle_sleep: float = 30.0,
    max_cycles: int = 0,
    root: Path | str = ".",
    execute: Callable[..., Any] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    scrape_fn: Callable[..., dict[str, int]] | None = None,
    stop_fn: Callable[[], bool] | None = None,
    pause_fn: Callable[[], bool] | None = None,
) -> int:
    root_path = Path(root)
    family = family.lower()
    if family not in FAMILY_HOST_MARKERS:
        raise ValueError(f"unsupported ATS family {family!r}")

    if scrape_fn is None:
        sys.path.insert(0, str(root_path))
        from scripts.scrape.scrape_ats_boards import scrape_ats_boards

        scrape_fn = scrape_ats_boards

    stop = stop_fn or (lambda: (root_path / "STOP").exists())
    pause = pause_fn or (lambda: (root_path / "PAUSE").exists())

    def echo(msg: str) -> None:
        print(msg, flush=True)

    cycles = 0
    while True:
        if stop():
            echo(f"[ats-{family}] STOP — exiting")
            return 0
        while pause() and not stop():
            sleep(5.0)
        if stop():
            return 0

        if target_sent is not None:
            done = submitted_today_for_family(ledger_path, family)
            remaining = int(target_sent) - done
            if remaining <= 0:
                echo(f"[ats-{family}] target reached ({done}/{target_sent})")
                return 0
        else:
            remaining = None

        # Scraping every board every cycle is slow (dozens of dead slugs x timeout).
        # Reuse the queue for 10 minutes once it has content; rescan after the window.
        scrape_marker = root_path / "logs" / f"ats_scrape_{family}.json"
        _now = time.time()
        _last = 0.0
        try:
            if scrape_marker.exists():
                _last = float(json.loads(scrape_marker.read_text(encoding="utf-8")).get("at") or 0)
        except Exception:
            _last = 0.0
        _queue_has_rows = False
        try:
            _qp = Path(queue_path)
            _queue_has_rows = _qp.exists() and _qp.stat().st_size > 0
        except Exception:
            _queue_has_rows = False
        if _queue_has_rows and ((_now - _last) < 600 or family == "secondary"):
            stats: dict[str, Any] = {"skipped": "fresh_queue", "seconds_since_scrape": int(_now - _last)}
            echo(f"[ats-{family}] scrape skipped — queue fresh ({int(_now - _last)}s since last scrape)")
        else:
            stats = scrape_fn(
                queue_path=str(queue_path), config_path=str(config_path),
                max_per_run=scrape_max, ats_filter=family,
            )
            echo(f"[ats-{family}] scrape {json.dumps(stats, sort_keys=True)}")
            try:
                scrape_marker.parent.mkdir(parents=True, exist_ok=True)
                scrape_marker.write_text(json.dumps({"at": time.time()}), encoding="utf-8")
            except Exception:
                pass
        if stop():
            return 0

        if target_sent is not None:
            remaining = int(target_sent) - submitted_today_for_family(ledger_path, family)
            if remaining <= 0:
                return 0

        before = submitted_today_for_family(ledger_path, family)
        cmd = build_apply_command(
            family=family, config_path=str(config_path), candidate=candidate,
            remaining=remaining, send=send,
        )
        try:
            result = execute(cmd, cwd=str(root_path))
            rc = int(getattr(result, "returncode", result if isinstance(result, int) else 1))
        except Exception as exc:  # noqa: BLE001
            echo(f"[ats-{family}] run failed to launch: {exc}")
            rc = 1
        after = submitted_today_for_family(ledger_path, family)
        echo(f"[ats-{family}] apply pass rc={rc} confirmed_today {before}->{after}")

        cycles += 1
        if max_cycles and cycles >= max_cycles:
            return 0
        if not stop():
            sleep(idle_sleep)
