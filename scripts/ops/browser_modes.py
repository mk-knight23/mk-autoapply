"""Operator CLI for browser operating modes, engine enable/disable and independence.

    browser_modes.py show                       current mode, restrictions, engine states
    browser_modes.py mode <MODE>                set operating mode (validated, rollback snapshot)
    browser_modes.py enable <engine>            enable an installed engine (qualification still required)
    browser_modes.py disable <engine>           disable an engine (never uninstalls Chrome)
    browser_modes.py allow-chrome on|off        Google Chrome family restriction
    browser_modes.py allow-chromium on|off      Chromium-family restriction
    browser_modes.py prefer <workflow> e1,e2    ordered preference for a workflow
    browser_modes.py restore                    roll back to the previous configuration snapshot
    browser_modes.py validate                   reload + validate the configuration
    browser_modes.py engines [--json]           engine inventory (qualification, operations, metrics)
    browser_modes.py independence [--json]      write/print docs/CHROME-INDEPENDENCE.md + bench JSON
    browser_modes.py routes [--json]            route decision per workflow under the current mode

Every command is read-only on Chrome/profiles/queue; only the mode config file is written.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.automation import browser_config as bc  # noqa: E402


def _root(args: argparse.Namespace) -> Path:
    return Path(args.root).resolve() if getattr(args, "root", None) else Path.cwd()


def cmd_show(args: argparse.Namespace) -> int:
    root = _root(args)
    cfg = bc.load_browser_config(root)
    from core.automation.engine_inventory import engine_rows

    rows = engine_rows(root, config=cfg)
    out = {
        "config_path": str(bc.config_path(root)),
        "mode": cfg.get("mode"),
        "mode_description": bc.MODE_DESCRIPTIONS.get(str(cfg.get("mode")), ""),
        "allow_google_chrome": bool(cfg.get("allow_google_chrome", True)),
        "allow_chromium_family": bool(cfg.get("allow_chromium_family", True)),
        "preferences": cfg.get("preferences") or {},
        "config_errors": cfg.get("config_errors") or [],
        "families": bc.family_dependency_report(cfg)["families_permitted"],
        "engines": [
            {
                "name": r["name"],
                "family": r["family"],
                "installed": r["installed"],
                "enabled": r["enabled"],
                "qualification": r["qualification"],
                "scope": r["scope"],
                "permittedByMode": r["permittedByMode"],
                "tasksProcessed": r["tasksProcessed"],
            }
            for r in rows
        ],
        "previous_snapshots": len(cfg.get("previous") or []),
    }
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


def cmd_mode(args: argparse.Namespace) -> int:
    cfg = bc.set_mode(args.mode, _root(args))
    print(json.dumps({"mode": cfg["mode"], "config_path": str(bc.config_path(_root(args)))}, indent=2))
    return 0


def cmd_enable(args: argparse.Namespace) -> int:
    cfg = bc.set_engine_enabled(args.engine, True, _root(args))
    entry = (cfg.get("engines") or {}).get(args.engine) or {}
    print(json.dumps({"engine": args.engine, "enabled": True, "scope": entry.get("scope", "")}, indent=2))
    return 0


def cmd_disable(args: argparse.Namespace) -> int:
    cfg = bc.set_engine_enabled(args.engine, False, _root(args))
    entry = (cfg.get("engines") or {}).get(args.engine) or {}
    print(json.dumps({"engine": args.engine, "enabled": False, "scope": entry.get("scope", "")}, indent=2))
    return 0


def _onoff(value: str) -> bool:
    return str(value).strip().lower() in {"on", "1", "true", "yes", "enable"}


def cmd_allow_chrome(args: argparse.Namespace) -> int:
    cfg = bc.set_family_restriction(allow_google_chrome=_onoff(args.value), root=_root(args))
    print(json.dumps({"allow_google_chrome": cfg["allow_google_chrome"]}, indent=2))
    return 0


def cmd_allow_chromium(args: argparse.Namespace) -> int:
    cfg = bc.set_family_restriction(allow_chromium_family=_onoff(args.value), root=_root(args))
    print(json.dumps({"allow_chromium_family": cfg["allow_chromium_family"]}, indent=2))
    return 0


def cmd_prefer(args: argparse.Namespace) -> int:
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    cfg = bc.set_preference(args.workflow, engines, _root(args))
    print(json.dumps({"preferences": cfg.get("preferences")}, indent=2))
    return 0


def cmd_domain_pref(args: argparse.Namespace) -> int:
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    cfg = bc.set_domain_preference(args.domain, engines, _root(args))
    print(json.dumps({"domain_preferences": cfg.get("domain_preferences") or {}}, indent=2))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    cfg = bc.restore_previous(_root(args))
    print(json.dumps({"restored": True, "mode": cfg["mode"],
                      "allow_google_chrome": cfg["allow_google_chrome"],
                      "remaining_snapshots": len(cfg.get("previous") or [])}, indent=2))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = bc.load_browser_config(_root(args), apply_env=False)
    errors = cfg.get("config_errors") or []
    print(json.dumps({"valid": not errors, "errors": errors, "mode": cfg.get("mode")}, indent=2))
    return 0 if not errors else 1


def cmd_engines(args: argparse.Namespace) -> int:
    from core.automation.engine_inventory import engine_rows

    rows = engine_rows(_root(args))
    print(json.dumps({"engines": rows}, indent=2, sort_keys=True))
    return 0


def cmd_independence(args: argparse.Namespace) -> int:
    from core.diagnostics import chrome_independence as ci

    root = _root(args)
    if args.write:
        report = ci.write_report(root)
    else:
        report = ci.build_independence(root)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def cmd_routes(args: argparse.Namespace) -> int:
    from core.automation.capabilities import TASK_DISCOVER, TASK_PREPARE, TASK_SUBMIT
    from core.automation.router import AutomationRouter

    root = _root(args)
    cfg = bc.load_browser_config(root)
    router = AutomationRouter(config_root=root)
    rows = []
    for workflow, task_kind in (
        (bc.WORKFLOW_DISCOVERY, TASK_DISCOVER),
        (bc.WORKFLOW_FORM_INSPECTION, TASK_PREPARE),
        (bc.WORKFLOW_APPLICATION_PREP, TASK_PREPARE),
        (bc.WORKFLOW_SUBMISSION, TASK_SUBMIT),
    ):
        ctx = {"workflow": workflow, "candidate_id": "MK-0001", "live_submission_allowed": False,
               "browser_allowed": True}
        d = router.route(task_kind, ctx)
        rows.append({"workflow": workflow, "mode": d.mode, "engine": d.engine, "reason": d.reason[:300],
                     "missing_capability": d.missing_capability, "recommended_action": d.recommended_action})
    print(json.dumps({"mode": cfg.get("mode"), "routes": rows}, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="", help="state root (default: current directory)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show").set_defaults(fn=cmd_show)
    p = sub.add_parser("mode")
    p.add_argument("mode", choices=list(bc.MODES))
    p.set_defaults(fn=cmd_mode)
    for name, fn in (("enable", cmd_enable), ("disable", cmd_disable)):
        p = sub.add_parser(name)
        p.add_argument("engine", choices=sorted(set(bc.ENGINE_META) - {"human_review"}))
        p.set_defaults(fn=fn)
    p = sub.add_parser("allow-chrome")
    p.add_argument("value", choices=["on", "off"])
    p.set_defaults(fn=cmd_allow_chrome)
    p = sub.add_parser("allow-chromium")
    p.add_argument("value", choices=["on", "off"])
    p.set_defaults(fn=cmd_allow_chromium)
    p = sub.add_parser("prefer")
    p.add_argument("workflow", choices=list(bc.WORKFLOWS))
    p.add_argument("engines", help="comma separated engine ids in preference order")
    p.set_defaults(fn=cmd_prefer)
    p = sub.add_parser("domain-pref")
    p.add_argument("domain", help="hostname (suffix match), e.g. boards.greenhouse.io")
    p.add_argument("engines", help="comma separated engine ids in preference order")
    p.set_defaults(fn=cmd_domain_pref)
    sub.add_parser("restore").set_defaults(fn=cmd_restore)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    sub.add_parser("engines").set_defaults(fn=cmd_engines)
    p = sub.add_parser("independence")
    p.add_argument("--write", action="store_true")
    p.set_defaults(fn=cmd_independence)
    sub.add_parser("routes").set_defaults(fn=cmd_routes)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
