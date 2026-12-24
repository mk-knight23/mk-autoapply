"""CLI: browserless shared discovery pass over the configured public ATS boards.

Dry-run by default (fetch + validate + report only). ``--apply`` ingests into the canonical
shared catalog; ``--distribute`` also pushes role-matching jobs to un-stopped candidates.

    .venv/bin/python scripts/ops/browserless_discovery.py --max-boards 10
    .venv/bin/python scripts/ops/browserless_discovery.py --apply --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.discovery.routine_step import run_browserless_discovery, summary_line  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Browserless shared discovery over public ATS boards (dry-run default).")
    ap.add_argument("--root", default=str(ROOT_DIR), help="Runtime root (STOP/PAUSE markers, config, logs).")
    ap.add_argument("--config", default=None, help="Config YAML (default <root>/config.yaml).")
    ap.add_argument("--data-root", default=None, help="Canonical candidate data root (default ~/mk-autoapply-data).")
    ap.add_argument("--apply", action="store_true", help="Write validated jobs into the shared catalog.")
    ap.add_argument("--distribute", action="store_true", help="Also distribute catalog jobs to eligible candidates (implies --apply).")
    ap.add_argument("--max-boards", type=int, default=None, help="Limit boards for a smoke run.")
    ap.add_argument("--families", default="greenhouse,lever,ashby", help="Comma-separated ATS families.")
    ap.add_argument("--titles", default="all", choices=["all", "ai"], help="'all' for shared catalog (default), 'ai' for legacy AI filter.")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    report = run_browserless_discovery(
        root=args.root,
        config_path=args.config,
        data_root=args.data_root,
        apply=bool(args.apply or args.distribute),
        distribute=bool(args.distribute),
        max_boards=args.max_boards,
        titles=args.titles,
        families=tuple(f.strip() for f in args.families.split(",") if f.strip()),
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    else:
        print(f"[browserless-discovery] {summary_line(report)}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
