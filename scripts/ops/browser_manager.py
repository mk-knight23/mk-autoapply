"""Browser & tab manager CLI for MK AutoApply V1.

Commands (run from the live runtime root ``~/.mk-autoapply-live`` or any data root)::

    python scripts/ops/browser_manager.py status            # registry + managed browsers
    python scripts/ops/browser_manager.py tabs              # live page targets + classification
    python scripts/ops/browser_manager.py inspect           # full JSON inventory
    python scripts/ops/browser_manager.py cleanup --dry-run # watchdog policy preview
    python scripts/ops/browser_manager.py cleanup --apply   # close policy-eligible tabs
    python scripts/ops/browser_manager.py close-idle        # close IDLE/BLANK reusable tabs
    python scripts/ops/browser_manager.py stats             # registry counters/limits
    python scripts/ops/browser_manager.py doctor            # health checks

Common options: ``--candidate MK-0001``, ``--root .``, ``--port 9222``, ``--profile user_data``,
``--all-managed`` (inspect every managed candidate browser found via ps), ``--json``.

Safety: only tabs with a registry record in a closable state (COMPLETED / FAILED / ABANDONED /
expired BLANK / expired IDLE) and a free lease are closed. Active, protected, submission-pending,
manual-review and unknown/unregistered tabs are always preserved.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.browser.tab_manager import (  # noqa: E402
    TabLimits,
    TabManager,
    TabState,
    cdp_list_targets,
    chrome_memory_mb,
    redact_url,
)

AUTOMATION_HOST_MARKERS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "ziprecruiter.com",
    "simplyhired.",
    "indeed.com",
    "wellfound.com",
    "hiring.cafe",
    "jobs.google.com",
    "workable.com",
    "smartrecruiters.com",
    "teamtailor.com",
)
PROFILE_HOST_MARKERS = ("my.greenhouse.io", "profile.", "linkedin.com", "mail.google.com")
BLANK_URLS = {"", "about:blank", "chrome://newtab/", "chrome://newtab", "newtab"}


def _host(url: str) -> str:
    try:
        return urlsplit(str(url or "")).netloc.lower()
    except Exception:
        return ""


def _classify_live_target(target: dict, registry_by_target: dict[str, dict], now: float) -> dict:
    """Classify a live CDP page target relative to the registry (never guesses ownership)."""
    raw_url = str(target.get("url") or "")
    tid = str(target.get("id") or "")
    rec = registry_by_target.get(tid)
    row: dict = {
        "targetId": tid,
        "url": redact_url(raw_url),
        "host": _host(raw_url) or "(blank)",
        "title": str(target.get("title") or "")[:80],
        "registered": bool(rec),
        "candidate": str(rec.get("candidate") or "") if rec else "",
        "state": str(rec.get("state") or "") if rec else "",
        "purpose": str(rec.get("purpose") or "") if rec else "",
        "platform": str(rec.get("platform") or "") if rec else "",
        "owner": str(rec.get("owner") or "") if rec else "",
        "ageSec": round(now - float(rec.get("created_at") or now), 1) if rec else None,
        "classification": "",
    }
    if rec:
        row["classification"] = f"managed:{rec.get('state')}"
        return row
    if raw_url.lower() in BLANK_URLS or raw_url.startswith("chrome://newtab"):
        row["classification"] = "blank_unregistered"
        return row
    host = row["host"]
    if any(host == m or host.endswith("." + m) for m in PROFILE_HOST_MARKERS if "." in m):
        row["classification"] = "profile_or_personal"
        return row
    if any(host == m or host.endswith("." + m) for m in AUTOMATION_HOST_MARKERS):
        row["classification"] = "automation_unregistered_needs_review"
        return row
    row["classification"] = "unknown_or_personal"
    return row


def collect_inventory(root: Path, candidate: str, port: int, *, all_managed: bool = False) -> dict:
    now = time.time()
    mgr = TabManager(root, candidate=candidate, port=port)
    registry = {str(r.get("target_id")): r for r in mgr.list_tabs() if r.get("target_id")}
    ports = [port]
    if all_managed:
        try:
            from core.orchestration.browser_hygiene import discover_browsers

            ports = sorted({b.port for b in discover_browsers() if b.port} | {port})
        except Exception:
            pass
    browsers = []
    for p in ports:
        targets = cdp_list_targets(p)
        pages = [_classify_live_target(t, registry, now) for t in targets]
        browsers.append(
            {
                "port": p,
                "reachable": bool(targets) or _cdp_ok(p),
                "tabCount": len(pages),
                "memoryMb": chrome_memory_mb(p),
                "pages": pages,
            }
        )
    return {"at": now, "candidate": candidate, "registryTabs": mgr.list_tabs(), "browsers": browsers}


def _cdp_ok(port: int) -> bool:
    try:
        import urllib.request

        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/version", timeout=1.0) as r:  # nosec B310
            return r.status == 200
    except Exception:
        return False


def cmd_status(args) -> int:
    mgr = TabManager(Path(args.root), candidate=args.candidate, port=args.port)
    stats = mgr.get_tab_statistics()
    inv = collect_inventory(Path(args.root), args.candidate, args.port, all_managed=args.all_managed)
    if args.json:
        print(json.dumps({"stats": stats, "inventory": inv}, indent=2, default=str))
        return 0
    print(f"=== MK browser/tab status — {args.candidate} (root {Path(args.root).resolve()}) ===")
    print(f"registry: {len(inv['registryTabs'])} open records | states={stats.get('counts')}")
    c = stats.get("counters") or {}
    print(f"today: created={c.get('created_today')} closed={c.get('closed_today')} reused={c.get('reused_today')}"
          f" | totals: closed={c.get('closed_total')} reused={c.get('reused_total')}")
    lim = stats.get("limits") or {}
    print(f"limits: app={lim.get('max_application_tabs_per_candidate')} disc={lim.get('max_discovery_tabs_per_candidate')}"
          f" regular={lim.get('max_regular_tabs_per_candidate')} popup={lim.get('max_temporary_popups_per_candidate')}"
          f" global_regular={lim.get('max_global_regular_tabs')} global_managed={lim.get('max_global_managed_tabs')}")
    for b in inv["browsers"]:
        print(f"\nCDP {b['port']}: reachable={b['reachable']} tabs={b['tabCount']} memory={b['memoryMb']} MB")
        for p in b["pages"]:
            print(f"  - [{p['classification']:<36s}] {p['host'][:34]:<34s} {p['url'][:70]}")
        if not b["reachable"]:
            print("  (CDP unreachable — browser not running)")
    return 0


def cmd_tabs(args) -> int:
    inv = collect_inventory(Path(args.root), args.candidate, args.port, all_managed=args.all_managed)
    if args.json:
        print(json.dumps(inv, indent=2, default=str))
        return 0
    for b in inv["browsers"]:
        print(f"CDP {b['port']} — {b['tabCount']} page targets, {b['memoryMb']} MB")
        for p in b["pages"]:
            age = "" if p["ageSec"] is None else f" age={p['ageSec']}s"
            print(f"  {p['targetId'][:12]:<12s} {p['classification']:<36s} {p['host'][:32]:<32s}{age}")
    return 0


def cmd_inspect(args) -> int:
    inv = collect_inventory(Path(args.root), args.candidate, args.port, all_managed=args.all_managed)
    mgr = TabManager(Path(args.root), candidate=args.candidate, port=args.port)
    payload = {
        "inventory": inv,
        "stats": mgr.get_tab_statistics(),
        "registry": mgr.list_tabs(include_closed=False),
        "limits": TabLimits.from_env().to_dict(),
    }
    print(json.dumps(payload, indent=2, default=str))
    return 0


def cmd_cleanup(args) -> int:
    mgr = TabManager(Path(args.root), candidate=args.candidate, port=args.port)
    apply = bool(args.apply) and not bool(args.dry_run)
    t0 = time.time()
    before = collect_inventory(Path(args.root), args.candidate, args.port, all_managed=args.all_managed)
    mem_before = sum(b["memoryMb"] for b in before["browsers"])
    tabs_before = sum(b["tabCount"] for b in before["browsers"])
    sweep = mgr.watchdog_sweep(apply=apply)
    after = collect_inventory(Path(args.root), args.candidate, args.port, all_managed=args.all_managed)
    mem_after = sum(b["memoryMb"] for b in after["browsers"])
    tabs_after = sum(b["tabCount"] for b in after["browsers"])
    needs_review = [
        p for b in after["browsers"] for p in b["pages"]
        if p["classification"] in ("automation_unregistered_needs_review", "unknown_or_personal")
    ]
    report = {
        "mode": "apply" if apply else "dry_run",
        "candidate": args.candidate,
        "tabsBefore": tabs_before,
        "tabsAfter": tabs_after,
        "tabsClosed": len(sweep.get("closed") or []),
        "closed": sweep.get("closed") or [],
        "closeReasons": sweep.get("reasons") or {},
        "protected": sweep.get("protected") or [],
        "preserved": [p for b in after["browsers"] for p in b["pages"] if p["classification"] not in ("managed:CLOSED",)],
        "needsReview": needs_review,
        "memoryBeforeMb": round(mem_before, 1),
        "memoryAfterMb": round(mem_after, 1),
        "memoryReclaimedMb": round(max(0.0, mem_before - mem_after), 1),
        "elapsedSec": round(time.time() - t0, 2),
    }
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(f"[cleanup:{report['mode']}] tabs {tabs_before} -> {tabs_after} (closed {report['tabsClosed']}), "
              f"memory {report['memoryBeforeMb']} -> {report['memoryAfterMb']} MB "
              f"(reclaimed {report['memoryReclaimedMb']} MB), preserved {len(report['preserved'])}, "
              f"needs-review {len(needs_review)}, elapsed {report['elapsedSec']}s")
        if not apply and sweep.get("closed"):
            print("  dry-run only — pass --apply to close the eligible registry tabs above")
    return 0


def cmd_close_idle(args) -> int:
    mgr = TabManager(Path(args.root), candidate=args.candidate, port=args.port)
    closed = mgr.close_idle_tabs() if args.apply or args.close_idle_apply else []
    if args.apply:
        closed += mgr.close_completed_tabs() + mgr.close_abandoned_tabs()
    if args.json:
        print(json.dumps({"closed": closed, "mode": "apply" if args.apply else "dry_run"}, indent=2))
    else:
        print(f"[close-idle] {'closed ' + str(len(closed)) if args.apply else 'dry-run (pass --apply)'}"
              + (f": {closed}" if closed else ""))
    return 0


def cmd_stats(args) -> int:
    mgr = TabManager(Path(args.root), candidate=args.candidate, port=args.port)
    print(json.dumps(mgr.get_tab_statistics(), indent=2, default=str))
    return 0


def cmd_doctor(args) -> int:
    root = Path(args.root)
    mgr = TabManager(root, candidate=args.candidate, port=args.port)
    checks = []
    try:
        mgr.get_tab_statistics()
        checks.append(("registry", True, str(mgr.state_path)))
    except Exception as exc:  # noqa: BLE001
        checks.append(("registry", False, type(exc).__name__))
    reachable = _cdp_ok(args.port)
    checks.append(("cdp_port", reachable, f"127.0.0.1:{args.port}"))
    if reachable:
        from core.common.browser import verify_cdp_profile_ownership

        try:
            ok, reason = verify_cdp_profile_ownership(args.port, root / args.profile)
            checks.append(("profile_ownership", bool(ok), str(reason)))
        except Exception as exc:  # noqa: BLE001
            checks.append(("profile_ownership", False, type(exc).__name__))
    lim = TabLimits.from_env()
    stat = mgr.get_tab_statistics()
    open_tabs = sum(int(v) for k, v in (stat.get("counts") or {}).items() if k != TabState.CLOSED.value)
    checks.append(("tab_admission", open_tabs <= lim.max_global_managed_tabs,
                   f"open={open_tabs} limit={lim.max_global_managed_tabs}"))
    out = [{"check": c, "ok": ok, "detail": d} for c, ok, d in checks]
    if args.json:
        print(json.dumps({"ok": all(c["ok"] for c in out), "checks": out}, indent=2))
    else:
        for c in out:
            print(f"[{'ok' if c['ok'] else 'FAIL'}] {c['check']}: {c['detail']}")
    return 0 if all(c["ok"] for c in out) else 1


def cmd_repair(args) -> int:
    """Repair a corrupted tab registry (backup preserved; verifies live ``mk-tab:`` markers)."""
    mgr = TabManager(Path(args.root), candidate=args.candidate, port=args.port)
    recovery = mgr.registry_recovery()
    report = None
    if args.apply:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{args.port}")
                if not browser.contexts:
                    raise RuntimeError("no browser context to verify")
                # Inspect markers while Playwright is still connected.
                report = mgr.repair_registry(apply=True, pages=list(browser.contexts[0].pages))
        except Exception as exc:
            recovery["cdp_error"] = type(exc).__name__
    if report is None:
        report = mgr.repair_registry(apply=False)
    report["recovery_before"] = recovery
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"registry needs_repair={recovery.get('needs_repair')} backup={recovery.get('corrupt_backup') or '-'}")
        print(f"verified_targets={len(report.get('verified_targets') or [])} reconstructed={report.get('reconstructed')}")
        if not args.apply:
            print("dry-run: pass --apply to rewrite the registry from verified targets")
        elif not report["applied"]:
            print("repair blocked: unable to verify live browser targets")
    return 1 if args.apply and not report["applied"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MK AutoApply V1 browser & tab manager")
    ap.add_argument("command", choices=["status", "tabs", "inspect", "cleanup", "close-idle", "stats", "doctor", "repair"])
    ap.add_argument("--root", default=os.environ.get("MK_TAB_STATE_ROOT") or ".")
    ap.add_argument("--candidate", default=os.environ.get("MK_CANDIDATE", "MK-0001"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MK_CDP_PORT", "9222") or 9222))
    ap.add_argument("--profile", default="user_data")
    ap.add_argument("--all-managed", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--close-idle-apply", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    handlers = {
        "status": cmd_status,
        "tabs": cmd_tabs,
        "inspect": cmd_inspect,
        "cleanup": cmd_cleanup,
        "close-idle": cmd_close_idle,
        "stats": cmd_stats,
        "doctor": cmd_doctor,
        "repair": cmd_repair,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
