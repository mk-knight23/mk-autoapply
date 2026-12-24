"""Read-only privacy exposure audit for MK AutoApply repositories.

Scans the working tree's Git-tracked files and the full Git history file list for private
candidate artifacts (profiles, answers, resumes, ledgers, browser data, env files) without
printing file contents or secret values.

Usage:
    .venv/bin/python scripts/ops/privacy_audit.py [--repo PATH ...] [--json]
Exit code: 0 normally; with ``--fail-on-exposure`` exits 1 when exposures are found.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]

# File names/patterns that must never be tracked in a public repo.
PRIVATE_NAMES = {
    "profile.json", "answers.json", "applications.csv", "answers.example.json",
    ".env", "private.yaml", "private.yml", "handler_private.yaml",
    "cookies", "login data", "local state", "queue_state.json",
}
PRIVATE_PATH_PATTERNS = (
    re.compile(r"(^|/)knowledge/(answers|profile)\.json$", re.I),
    re.compile(r"(^|/)resumes?/.*\.(pdf|docx?|txt)$", re.I),
    re.compile(r"(^|/)(user_data|browser_data|handler_data)/", re.I),
    re.compile(r"(^|/)logs/(evidence|unknown_questions\.json)", re.I),
    re.compile(r"(^|/)\.env(\.|$)", re.I),
    re.compile(r"(^|/)candidates/MK-\d{4}/", re.I),
)
SAFE_IGNORE_PATHS = (".env.example", "answers.example.json", "profile.example.json", "config.example.yaml")


def _is_private_path(path: str) -> bool:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    base = os.path.basename(p).lower()
    if p in SAFE_IGNORE_PATHS or base in SAFE_IGNORE_PATHS or base.endswith(".example") or ".example." in base:
        return False
    if base in PRIVATE_NAMES:
        return True
    return any(rx.search(p) for rx in PRIVATE_PATH_PATTERNS)


def _git(repo: Path, args: list[str], timeout: float = 20.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def audit_repo(repo: Path) -> dict[str, Any]:
    repo = Path(repo).expanduser().resolve()
    result: dict[str, Any] = {
        "repo": str(repo),
        "is_git": (repo / ".git").exists(),
        "tracked_sensitive": [],
        "history_sensitive": [],
        "history_sensitive_count": 0,
        "nested_git_dirs": [],
        "public_remote": False,
    }
    if not result["is_git"]:
        return result
    rc, out = _git(repo, ["ls-files"])
    if rc == 0:
        result["tracked_sensitive"] = sorted({_p for _p in out.splitlines() if _is_private_path(_p)})
    rc, out = _git(repo, ["log", "--all", "--name-only", "--pretty=format:"])
    if rc == 0:
        hist = {p for p in out.splitlines() if p.strip() and _is_private_path(p.strip())}
        result["history_sensitive"] = sorted(hist)
        result["history_sensitive_count"] = len(hist)
    rc, out = _git(repo, ["remote", "-v"])
    if rc == 0:
        result["public_remote"] = any("github.com" in line.lower() for line in out.splitlines())
    # find nested git repositories (accidental duplicate checkouts/publication risk)
    for cur, dirs, files in os.walk(repo):
        if ".git" in dirs and Path(cur) != repo:
            result["nested_git_dirs"].append(str(Path(cur).relative_to(repo)))
            dirs.remove(".git")
        dirs[:] = [d for d in dirs if d not in (".venv", "node_modules")]
    result["exposed"] = bool(result["tracked_sensitive"] or result["history_sensitive"])
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only privacy exposure audit.")
    ap.add_argument("--repo", action="append", default=None, help="Repo path (default: current project + sibling handler repo if present).")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fail-on-exposure", action="store_true")
    args = ap.parse_args(argv)
    repos: list[Path] = []
    if args.repo:
        repos = [Path(r).expanduser() for r in args.repo]
    else:
        repos = [ROOT_DIR]
        sibling = ROOT_DIR.parent / "mk-handler-pilot"
        if sibling.is_dir():
            repos.append(sibling)
    reports = [audit_repo(r) for r in repos]
    payload = {"repos": reports, "any_exposure": any(r.get("exposed") for r in reports)}
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for r in reports:
            print(
                f"{r['repo']}: git={r['is_git']} exposed={r.get('exposed', False)} "
                f"tracked_sensitive={len(r['tracked_sensitive'])} history_sensitive={r['history_sensitive_count']} "
                f"nested_git={len(r['nested_git_dirs'])} public_remote={r['public_remote']}"
            )
            for p in r["tracked_sensitive"][:20]:
                print(f"  tracked: {p}")
            for p in r["history_sensitive"][:20]:
                print(f"  history: {p}")
    if args.fail_on_exposure and payload["any_exposure"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
