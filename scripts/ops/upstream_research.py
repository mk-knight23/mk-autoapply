"""Record upstream open-source repository facts used for MK AutoApply integration decisions.

Reads public GitHub metadata only (no cloning, no code execution) through the authenticated
``gh`` CLI when available, falling back to unauthenticated REST. Writes a compact JSON record
(repo, license, default branch, latest commit sha/date, latest release tag, archived flag,
stars) so the dependency decision matrix cites verified facts instead of assumptions.

Usage:  .venv/bin/python scripts/ops/upstream_research.py [--out docs/upstream_repos.json]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]

REPOS: tuple[str, ...] = (
    "Tencent/BrowserSkill",
    "Luna44493/dwarf-fortress-tools",
    "firecrawl/firecrawl",
    "unclecode/crawl4ai",
    "wzyn20051216/solidworks-automation-skill",
    "helloHub1212/dsh-windows-mcp",
    "microsoft/playwright",
    "vercel-labs/agent-browser",
    "Panniantong/Agent-Reach",
    "D4Vinci/Scrapling",
    "Reqeique/auto-apply",
)


def _gh_api(path: str, *, timeout: float = 20.0) -> dict | None:
    gh = shutil.which("gh")
    if gh:
        try:
            proc = subprocess.run(
                [gh, "api", path],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return json.loads(proc.stdout)
            if proc.returncode != 0 and "HTTP 404" in (proc.stderr or ""):
                return None
        except Exception:
            pass
    url = f"https://api.github.com{path}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "mk-autoapply-research"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def describe(repo: str) -> dict:
    info = _gh_api(f"/repos/{repo}")
    if not info:
        return {"repo": repo, "available": False, "reason": "not_found_or_inaccessible"}
    license_obj = info.get("license") or {}
    out: dict = {
        "repo": repo,
        "available": True,
        "html_url": info.get("html_url"),
        "description": (info.get("description") or "")[:200],
        "license_spdx": license_obj.get("spdx_id") or "NOASSERTION",
        "license_name": license_obj.get("name") or "",
        "stars": info.get("stargazers_count"),
        "archived": bool(info.get("archived")),
        "default_branch": info.get("default_branch") or "main",
        "pushed_at": info.get("pushed_at"),
        "latest_commit": None,
        "latest_release": None,
        "open_issues": info.get("open_issues_count"),
    }
    branch = out["default_branch"]
    commit = _gh_api(f"/repos/{repo}/commits/{branch}")
    if commit:
        out["latest_commit"] = {
            "sha": str(commit.get("sha") or "")[:12],
            "date": ((commit.get("commit") or {}).get("committer") or {}).get("date"),
        }
    release = _gh_api(f"/repos/{repo}/releases/latest")
    if release:
        out["latest_release"] = {"tag": release.get("tag_name"), "published_at": release.get("published_at")}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record upstream GitHub repo facts for dependency decisions.")
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "upstream_repos.json"))
    ap.add_argument("--repo", action="append", default=None, help="Limit to specific repo(s) (owner/name).")
    args = ap.parse_args(argv)
    targets = tuple(args.repo) if args.repo else REPOS
    rows = [describe(repo) for repo in targets]
    payload = {"repos": rows, "count": len(rows), "available": sum(1 for r in rows if r.get("available"))}
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[upstream-research] repos={payload['count']} available={payload['available']} -> {out_path}")
    for row in rows:
        if row.get("available"):
            print(f"  {row['repo']}: license={row['license_spdx']} stars={row['stars']} commit={(row.get('latest_commit') or {}).get('sha')} release={(row.get('latest_release') or {}).get('tag')} archived={row['archived']}")
        else:
            print(f"  {row['repo']}: UNAVAILABLE ({row.get('reason')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
