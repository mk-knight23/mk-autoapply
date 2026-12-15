"""Synchronize / verify every version reference against the authoritative VERSION file.

Release rules (docs/RELEASE_PROCESS.md):
  * VERSION at the repo root is the single source of truth.
  * A completed, tested release increments the patch number by exactly 0.0.1.
  * Derived references that must match: README badge, web/package.json,
    web/index.html (SoftwareApplication structured data) and the built
    web/src/data/snapshot.json (regenerate with scripts/web/build_web_data.py).

Usage:
  python scripts/ops/version_sync.py --print     # show current version
  python scripts/ops/version_sync.py --check     # exit 1 if any reference is stale (CI)
  python scripts/ops/version_sync.py --sync      # rewrite derived references from VERSION
  python scripts/ops/version_sync.py --bump      # VERSION += 0.0.1, then --sync
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION_FILE = ROOT / "VERSION"
BADGE_RE = re.compile(r"version-(\d+\.\d+\.\d+)-success")


def read_version() -> str:
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def bump_patch(version: str) -> str:
    parts = version.strip().split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise SystemExit(f"VERSION is not MAJOR.MINOR.PATCH: {version!r}")
    major, minor, patch = (int(p) for p in parts)
    return f"{major}.{minor}.{patch + 1}"


def _sync_readme(version: str) -> bool:
    p = ROOT / "README.md"
    if not p.exists():
        return False
    s = p.read_text(encoding="utf-8")
    new = BADGE_RE.sub(f"version-{version}-success", s, count=1)
    if new != s:
        p.write_text(new, encoding="utf-8")
        return True
    return False


def _sync_web_package(version: str) -> bool:
    p = ROOT / "web" / "package.json"
    if not p.exists():
        return False
    s = p.read_text(encoding="utf-8")
    new = re.sub(r'("version":\s*")[^"]+(")', rf"\g<1>{version}\g<2>", s, count=1)
    if new != s:
        p.write_text(new, encoding="utf-8")
        return True
    return False


def _sync_web_index(version: str) -> bool:
    p = ROOT / "web" / "index.html"
    if not p.exists():
        return False
    s = p.read_text(encoding="utf-8")
    new = re.sub(r'("softwareVersion":\s*")[^"]+(")', rf"\g<1>{version}\g<2>", s)
    new = re.sub(r'(<meta name="mk:version" content=")[^"]+(")', rf"\g<1>{version}\g<2>", new)
    if new != s:
        p.write_text(new, encoding="utf-8")
        return True
    return False


def sync(version: str) -> list[str]:
    changed = []
    if _sync_readme(version):
        changed.append("README.md")
    if _sync_web_package(version):
        changed.append("web/package.json")
    if _sync_web_index(version):
        changed.append("web/index.html")
    return changed


def check(version: str) -> list[str]:
    problems: list[str] = []
    readme = ROOT / "README.md"
    if readme.exists():
        m = BADGE_RE.search(readme.read_text(encoding="utf-8"))
        if not m:
            problems.append("README.md: version badge not found")
        elif m.group(1) != version:
            problems.append(f"README.md badge is {m.group(1)}, VERSION is {version}")
    pkg = ROOT / "web" / "package.json"
    if pkg.exists():
        try:
            pv = json.loads(pkg.read_text(encoding="utf-8")).get("version")
            if pv != version:
                problems.append(f"web/package.json version is {pv}, VERSION is {version}")
        except Exception as exc:  # pragma: no cover
            problems.append(f"web/package.json unreadable: {exc}")
    idx = ROOT / "web" / "index.html"
    if idx.exists():
        html = idx.read_text(encoding="utf-8")
        m = re.search(r'"softwareVersion":\s*"([^"]+)"', html)
        if not m:
            problems.append("web/index.html: softwareVersion missing")
        elif m.group(1) != version:
            problems.append(f"web/index.html softwareVersion is {m.group(1)}, VERSION is {version}")
    snap = ROOT / "web" / "src" / "data" / "snapshot.json"
    if snap.exists():
        try:
            sv = json.loads(snap.read_text(encoding="utf-8")).get("version")
            if sv != version:
                problems.append(
                    f"web/src/data/snapshot.json version is {sv}, VERSION is {version} "
                    "(re-run scripts/web/build_web_data.py)"
                )
        except Exception as exc:  # pragma: no cover
            problems.append(f"snapshot unreadable: {exc}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Version sync for MK AutoApply (VERSION is authoritative)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--print", action="store_true", help="print the current version")
    g.add_argument("--check", action="store_true", help="verify derived version references (exit 1 on drift)")
    g.add_argument("--sync", action="store_true", help="rewrite derived version references from VERSION")
    g.add_argument("--bump", action="store_true", help="increment patch by 0.0.1 and sync")
    args = ap.parse_args(argv)

    version = read_version()
    if args.bump:
        new_version = bump_patch(version)
        VERSION_FILE.write_text(new_version + "\n", encoding="utf-8")
        changed = sync(new_version)
        print(f"VERSION {version} -> {new_version} (changed: {', '.join(changed) or 'none'})")
        print("Next: update CHANGELOG.md, rebuild snapshot/web (scripts/web/build_web_data.py, npm run build),")
        print("      deploy gh-pages, commit, tag, and create the GitHub release (docs/RELEASE_PROCESS.md).")
        return 0
    if args.sync:
        changed = sync(version)
        print(f"synced to {version}: {', '.join(changed) or 'already in sync'}")
        return 0
    if args.check:
        problems = check(version)
        if problems:
            print(f"version drift (VERSION={version}):")
            for pr in problems:
                print(f"  - {pr}")
            print("fix: python scripts/ops/version_sync.py --sync && rebuild snapshot/web")
            return 1
        print(f"version OK: {version}")
        return 0
    print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
