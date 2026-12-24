"""Maintenance tick: idle-browser hygiene + cleanup with a JSON report.

Use from cron / Hermes scheduler:
    .venv/bin/python scripts/ops/maintenance_tick.py --apply --browser-cache --close-idle

Safe defaults: dry-run unless ``--apply``. Only managed Chrome profiles are inspected;
idle browsers (0 open pages + no active runner) are closed; disposable caches are pruned
only for closed profiles. Protected candidate data is never touched.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.orchestration.browser_hygiene import close_idle_browsers, discover_browsers  # noqa: E402
from scripts.ops.cleanup import run_cleanup  # noqa: E402


def run_maintenance(
    root: Path = ROOT_DIR,
    *,
    apply: bool = False,
    browser_cache: bool = False,
    close_idle: bool = False,
    shared_sync: bool = False,
    browserless_discovery: bool = False,
    browserless_apply: bool = False,
    browserless_distribute: bool = False,
    browserless_max_boards: int | None = None,
    engine_hygiene: bool = False,
    engine_idle_min: float = 10.0,
    data_roots: list[str] | None = None,
    keep_days: int = 1,
    keep_backups_days: int = 7,
) -> dict:
    roots = [Path(r).expanduser() for r in (data_roots or [])]
    if not roots:
        for candidate_root in (Path.home() / "mk-autoapply-data",):
            if candidate_root.is_dir():
                roots.append(candidate_root)
    report: dict = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "apply": apply,
        "root": str(root),
        "data_roots": [str(r) for r in roots],
    }
    cleanup = run_cleanup(
        root,
        apply=apply,
        keep_days=keep_days,
        keep_backups_days=keep_backups_days,
        data_roots=roots or None,
        browser_cache=browser_cache,
    )
    report["cleanup"] = cleanup
    if shared_sync:
        import subprocess
        script = ROOT_DIR / "scripts" / "ops" / "shared_discovery_sync.py"
        if script.is_file():
            cmd = [sys.executable, str(script), "--data-root", str(roots[0] if roots else Path.home() / "mk-autoapply-data"), "--json"]
            if apply:
                cmd.append("--apply")
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
                try:
                    report["shared_sync"] = json.loads(proc.stdout or "{}")
                except json.JSONDecodeError:
                    report["shared_sync"] = {"error": (proc.stdout or proc.stderr or "")[:300], "returncode": proc.returncode}
            except Exception as exc:
                report["shared_sync"] = {"error": str(exc)[:200]}
    if browserless_discovery:
        try:
            from core.discovery.routine_step import run_browserless_discovery, summary_line

            rep = run_browserless_discovery(
                root=root,
                data_root=(roots[0] if roots else None),
                apply=bool(browserless_apply or browserless_distribute),
                distribute=bool(browserless_distribute),
                max_boards=browserless_max_boards,
            )
            rep["summary"] = summary_line(rep)
            report["browserless_discovery"] = rep
        except Exception as exc:  # noqa: BLE001 - maintenance must survive discovery errors
            report["browserless_discovery"] = {"error": str(exc)[:200]}
    if close_idle:
        browsers = discover_browsers()
        closed = close_idle_browsers(browsers, apply=apply)
        report["browsers"] = {
            "managed": [b.to_dict() for b in browsers],
            "idle_eligible": [b.candidate for b in browsers if b.idle_eligible],
            "closed": closed,
        }
    if engine_hygiene:
        try:
            from core.orchestration.engine_hygiene import cleanup_engines

            report["engines"] = cleanup_engines(apply=apply, idle_timeout_min=engine_idle_min)
        except Exception as exc:  # noqa: BLE001 - maintenance must survive engine hygiene errors
            report["engines"] = {"error": str(exc)[:200]}
    report_dir = root / "logs" / "maintenance"
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / f"maintenance-{time.strftime('%Y%m%d')}.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError:
        pass
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Maintenance tick: idle Chrome close + cleanup.")
    ap.add_argument("--apply", action="store_true", help="Apply changes (default dry-run).")
    ap.add_argument("--browser-cache", action="store_true", help="Prune disposable caches of closed managed Chrome profiles.")
    ap.add_argument("--close-idle", action="store_true", help="Close verified idle managed Chrome instances (0 tabs, no runner).")
    ap.add_argument("--shared-sync", action="store_true", help="Sync public queues into the canonical shared job catalog.")
    ap.add_argument("--browserless-discovery", action="store_true",
                    help="Run one browserless ATS-board discovery pass (dry-run unless --browserless-apply).")
    ap.add_argument("--browserless-apply", action="store_true", help="Ingest browserless discovery results into the shared catalog.")
    ap.add_argument("--browserless-distribute", action="store_true",
                    help="Also distribute shared catalog jobs to eligible candidates (implies --browserless-apply).")
    ap.add_argument("--browserless-max-boards", type=int, default=None, help="Limit ATS boards for the discovery smoke run.")
    ap.add_argument("--engine-hygiene", action="store_true",
                    help="Inspect/shutdown idle lightweight engine processes (dry-run unless --apply).")
    ap.add_argument("--engine-idle-min", type=float, default=10.0,
                    help="Age threshold (minutes) after which a managed lightweight engine is shut down.")
    ap.add_argument("--data-root", action="append", default=None)
    ap.add_argument("--keep-days", type=int, default=1)
    ap.add_argument("--keep-backups-days", type=int, default=7)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = run_maintenance(
        apply=bool(args.apply),
        browser_cache=bool(args.browser_cache),
        close_idle=bool(args.close_idle),
        shared_sync=bool(args.shared_sync),
        browserless_discovery=bool(args.browserless_discovery),
        browserless_apply=bool(args.browserless_apply),
        browserless_distribute=bool(args.browserless_distribute),
        browserless_max_boards=args.browserless_max_boards,
        engine_hygiene=bool(args.engine_hygiene),
        engine_idle_min=float(args.engine_idle_min),
        data_roots=args.data_root,
        keep_days=args.keep_days,
        keep_backups_days=args.keep_backups_days,
    )
    c = report["cleanup"]
    mode = "APPLIED" if report["apply"] else "DRY-RUN"
    closed = report.get("browsers", {}).get("closed", [])
    disc = report.get("browserless_discovery", {}).get("summary")
    eng = report.get("engines", {})
    eng_note = ""
    if eng:
        eng_note = (f" engines={eng.get('managed_count', '?')}"
                    f" orphans={eng.get('orphan_count', '?')}"
                    f" engine_shutdown={len(eng.get('shutdown') or [])}")
    print(
        f"[maintenance:{mode}] reclaimed≈{c.get('reclaimed_bytes', 0) / (1024 * 1024):.2f}MB "
        f"browser_caches={c.get('browser_cache_dirs', 0)} old_bak={c.get('old_bak_files', 0)} "
        f"idle_closed={len(closed)}" + (f" browserless={disc}" if disc else "") + eng_note
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
