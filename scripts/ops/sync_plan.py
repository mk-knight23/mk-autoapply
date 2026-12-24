"""Reviewed synchronization plan: development repository -> live runtime (read-only).

The live runtime (~/.mk-autoapply-live) carries private candidate data and operational state.
This tool NEVER copies anything. It compares code paths and reports:

  * files that would be added / changed (excluding caches),
  * protected live-only paths that must be preserved,
  * live safety state (STOP/PAUSE, version, running processes is NOT probed here).

    .venv/bin/python scripts/ops/sync_plan.py --live ~/.mk-autoapply-live --out docs/SYNC-PLAN.md
"""

from __future__ import annotations

import argparse
import filecmp
import json
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

CODE_DIRS = ("core", "scripts", "tests", "web/src", "docs")
IGNORE_PARTS = {"__pycache__", ".pytest_cache", "node_modules", "dist", ".DS_Store"}

# Live-runtime paths that carry private state and are NEVER overwritten by a sync.
PROTECTED_EXACT = {
    "answers.json", "profile.json", "applications.csv", "queue_state.json",
    "account-holds.json", "CAMPAIGN.md", "STATUS.md", "STOP", "PAUSE", "VERSION",
    "config.yaml", "campaign_parallel.yaml", "logs", "queue", "user_data", "backups",
    "state", "resume.pdf", "cover_letter.pdf", ".venv",
}
PROTECTED_PATTERNS = ("campaign*.yaml", "*.bak*", "answers.json.bak*", "profile.json.bak*")


def _iter_files(base: Path, rel_dir: str) -> dict[str, Path]:
    root = base / rel_dir
    out: dict[str, Path] = {}
    if not root.is_dir():
        return out
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in IGNORE_PARTS for part in path.parts):
            continue
        out[str(path.relative_to(base))] = path
    return out


def _is_protected(rel: str) -> bool:
    first = rel.split("/", 1)[0]
    if first in PROTECTED_EXACT:
        return True
    name = Path(rel).name
    return any(Path(name).match(pat) for pat in PROTECTED_PATTERNS)


def build_plan(dev: Path, live: Path) -> dict:
    added: list[str] = []
    modified: list[str] = []
    identical = 0
    live_only: list[str] = []
    protected: list[str] = []
    for rel_dir in CODE_DIRS:
        dev_files = _iter_files(dev, rel_dir)
        live_files = _iter_files(live, rel_dir)
        for rel, path in sorted(dev_files.items()):
            if rel not in live_files:
                (protected if _is_protected(rel) else added).append(rel)
            elif not filecmp.cmp(path, live_files[rel], shallow=False):
                (protected if _is_protected(rel) else modified).append(rel)
            else:
                identical += 1
        for rel in sorted(live_files):
            if rel not in dev_files:
                live_only.append(rel)
    for name in sorted(p.name for p in live.iterdir()):
        if name in PROTECTED_EXACT and name not in {"logs", "queue", "user_data", "backups", "state", ".venv"}:
            protected.append(name)
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dev": str(dev),
        "live": str(live),
        "added": added,
        "modified": modified,
        "identical": identical,
        "live_only": live_only,
        "protected": sorted(set(protected)),
    }


def _public_path(path: str) -> str:
    home = str(Path.home())
    return path.replace(home, "~") if path.startswith(home) else path


def render_markdown(plan: dict) -> str:
    lines = [
        "# Production Synchronization Plan (dev → live runtime)",
        "",
        f"Generated: {plan['generated_at']}  ",
        f"Dev: `{_public_path(plan['dev'])}`  ",
        f"Live: `{_public_path(plan['live'])}`",
        "",
        "This is a **review artifact only** — nothing was copied. The live campaign is STOPPED;",
        "applying this plan requires an explicit owner decision and a fresh STOP handoff.",
        "",
        "## Files that would be added to the live runtime",
        "",
    ]
    lines += [f"- `{rel}`" for rel in plan["added"]] or ["- none"]
    lines += ["", "## Files that would be modified", ""]
    lines += [f"- `{rel}`" for rel in plan["modified"]] or ["- none"]
    lines += ["", "## Protected live-runtime paths (never overwritten)", ""]
    lines += [f"- `{rel}`" for rel in plan["protected"]] or ["- none"]
    lines += ["", "## Files present only in the live runtime (preserved as-is)", ""]
    lines += [f"- `{rel}`" for rel in plan["live_only"]] or ["- none"]
    lines += [
        "",
        "## Suggested reviewed apply (manual, after approval)",
        "",
        "```bash",
        f"rsync -avn --exclude '__pycache__' --exclude '*.pyc' {_public_path(plan['dev'])}/core/ {_public_path(plan['live'])}/core/",
        f"rsync -avn {_public_path(plan['dev'])}/scripts/ {_public_path(plan['live'])}/scripts/",
        f"rsync -avn {_public_path(plan['dev'])}/tests/ {_public_path(plan['live'])}/tests/",
        f"rsync -avn {_public_path(plan['dev'])}/web/src/ {_public_path(plan['live'])}/web/src/",
        f"rsync -avn {_public_path(plan['dev'])}/docs/ {_public_path(plan['live'])}/docs/",
        "# (dry-run with -n first; drop -n only after reviewing this plan)",
        "```",
        "",
        "Never sync: `answers.json`, `profile.json`, `applications.csv`, `logs/`, `queue/`,",
        "`user_data/`, `campaign*.yaml`, `STOP`/`PAUSE`, `state/`, `backups/`, `.venv`.",
        "",
        "## Verification after a future apply",
        "",
        "1. live `VERSION` matches the reviewed version;",
        "2. `logs/orchestrator/state.json` STOP state unchanged; 3. `.venv/bin/python -m unittest",
        "tests.test_tab_lifecycle_p0 tests.test_browser_operating_modes` inside the live root;",
        "4. `scripts/ops/browser_modes.py --root . show` reports the same mode as before.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", default=str(ROOT_DIR))
    ap.add_argument("--live", default=str(Path.home() / ".mk-autoapply-live"))
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "SYNC-PLAN.md"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    live = Path(args.live).expanduser()
    if not live.is_dir():
        print(json.dumps({"error": f"live root not found: {live}"}), file=sys.stderr)
        return 2
    plan = build_plan(Path(args.dev).resolve(), live.resolve())
    out_path = Path(args.out)
    out_path.write_text(render_markdown(plan), encoding="utf-8")
    if args.json:
        print(json.dumps(plan, indent=2))
    else:
        print(json.dumps({
            "added": len(plan["added"]), "modified": len(plan["modified"]),
            "identical": plan["identical"], "protected": len(plan["protected"]),
            "live_only": len(plan["live_only"]), "out": str(out_path),
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
