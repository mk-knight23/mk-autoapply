#!/usr/bin/env python3
"""Fetch approved registrations from the production intake API (outbound HTTPS only).

The production site (Vercel) exposes a private operator API. This tool runs on the
operator's machine and pulls one registration + its résumé into a local staging folder;
the existing `candidates.py import-intake <record.json>` command then creates the
candidate workspace (authorization pending, schedule disabled, idempotent).

Usage:
    intake_remote.py list  [--api https://mk-careers.vercel.app] [--status ready_for_import]
    intake_remote.py fetch MK-C-XXXXXX [--out ~/.mk-careers/intake-fetch]
    intake_remote.py mark  MK-C-XXXXXX --candidate MK-0004

Token: --token-file (default ~/.mk-careers/operator-token.txt) or CAREERS_OPERATOR_TOKEN.
The token is sent only to the API origin; redirects to private storage are followed
without the Authorization header so the token is never leaked to the blob host.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_API = "https://mk-careers.vercel.app"
DEFAULT_TOKEN_FILE = Path.home() / ".mk-careers" / "operator-token.txt"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def load_token(path: str | None) -> str:
    if path:
        return Path(path).expanduser().read_text(encoding="utf-8").strip()
    env = os.environ.get("CAREERS_OPERATOR_TOKEN", "").strip()
    if env:
        return env
    for candidate in (DEFAULT_TOKEN_FILE, Path.home() / ".mk-careers" / "operator-token.txt"):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()
    raise SystemExit("operator token not found: pass --token-file or set CAREERS_OPERATOR_TOKEN")


def api_call(api: str, token: str, action: str, params: dict | None = None, payload: dict | None = None, timeout: int = 30):
    url = f"{api.rstrip('/')}/api/operator?action={urllib.parse.quote(action)}"
    for key, value in (params or {}).items():
        url += f"&{urllib.parse.quote(key)}={urllib.parse.quote(str(value))}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": "mk-intake-remote/1.0"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"error": body[:200]}
        raise SystemExit(f"API error HTTP {exc.code}: {parsed.get('error') or parsed}")


def download_resume(api: str, token: str, reference: str, timeout: int = 60) -> tuple[bytes, str]:
    """Resolve the operator résumé redirect to a short-lived private URL and download it."""
    url = f"{api.rstrip('/')}/api/operator?action=resume&reference={urllib.parse.quote(reference)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "mk-intake-remote/1.0"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(req, timeout=timeout)
        raise SystemExit("expected a redirect to a short-lived résumé URL, got 200")
    except urllib.error.HTTPError as exc:
        if exc.code not in (301, 302, 303, 307, 308):
            raise SystemExit(f"manager API returned HTTP {exc.code} for {reference}")
        location = exc.headers.get("Location")
    if not location:
        raise SystemExit("no Location header on résumé redirect")
    # Never forward the bearer token to the storage host.
    with urllib.request.urlopen(urllib.request.Request(location, headers={"User-Agent": "mk-intake-remote/1.0"}), timeout=timeout) as resp:
        return resp.read(), (resp.headers.get("Content-Type") or "application/octet-stream")


def stage_record(item: dict, resume_bytes: bytes, out_dir: Path) -> Path:
    ref = item["reference"]
    folder = out_dir / ref
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    ext = (item.get("resume") or {}).get("ext") or "pdf"
    resume_filename = (item.get("resume") or {}).get("filename") or f"resume.{ext}"
    resume_path = folder / f"resume.{ext}"
    resume_path.write_bytes(resume_bytes)
    os.chmod(resume_path, 0o600)
    record = {
        "reference": ref,
        "submission_id": f"remote-{ref}",
        "full_name": item.get("full_name", ""),
        "email": item.get("email", ""),
        "phone": item.get("phone", ""),
        "city": item.get("city", ""),
        "country": item.get("country", ""),
        "employment_status": item.get("employment_status", ""),
        "years_experience": item.get("years_experience"),
        "current_role": item.get("current_role", ""),
        "desired_roles": item.get("desired_roles", ""),
        "work_arrangement": item.get("work_arrangement", ""),
        "linkedin": item.get("linkedin", ""),
        "github": item.get("github", ""),
        "portfolio": item.get("portfolio", ""),
        "consent": bool((item.get("consent") or {}).get("granted")),
        "consent_version": (item.get("consent") or {}).get("version") or "privacy-2026-12-28",
        "consent_at": (item.get("consent") or {}).get("at") or "",
        "created_at": item.get("created_at") or "",
        "resume_path": str(resume_path),
        "resume_filename": resume_filename,
        "source": "website",
    }
    record_path = folder / "record.json"
    record_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.chmod(record_path, 0o600)
    return record_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch registrations from the production MK Careers intake API")
    ap.add_argument("command", choices=["list", "show", "fetch", "mark"])
    ap.add_argument("reference", nargs="?")
    ap.add_argument("--api", default=os.environ.get("CAREERS_SITE_URL", DEFAULT_API))
    ap.add_argument("--token-file", default=None)
    ap.add_argument("--status", default=None, help="filter for list")
    ap.add_argument("--out", default=str(Path.home() / ".mk-careers" / "intake-fetch"))
    ap.add_argument("--candidate", default=None, help="candidate workspace id for mark")
    args = ap.parse_args(argv)

    token = load_token(args.token_file)

    if args.command == "list":
        data = api_call(args.api, token, "list", {"status": args.status} if args.status else None)
        items = data.get("items", [])
        for it in items:
            print(f"{it['reference']}  {it.get('status',''):20s}  {it.get('full_name','')[:28]:28s}  {it.get('created_at','')}")
        print(f"{len(items)} registration(s)", file=sys.stderr)
        return 0

    if not args.reference:
        raise SystemExit(f"reference is required for '{args.command}'")

    if args.command == "show":
        data = api_call(args.api, token, "item", {"reference": args.reference})
        print(json.dumps(data, indent=2))
        return 0

    if args.command == "mark":
        if not args.candidate:
            raise SystemExit("--candidate MK-000X is required for mark")
        data = api_call(args.api, token, "imported", payload={"action": "imported", "reference": args.reference, "candidate_id": args.candidate}, )
        item = data.get("item", {})
        print(json.dumps({"ok": True, "reference": args.reference, "status": item.get("status"), "import": item.get("import")}, indent=2))
        return 0

    # fetch
    data = api_call(args.api, token, "item", {"reference": args.reference})
    item = data["item"]
    resume_bytes, _ctype = download_resume(args.api, token, args.reference)
    record_path = stage_record(item, resume_bytes, Path(args.out).expanduser())
    print(json.dumps({
        "ok": True,
        "reference": args.reference,
        "record": str(record_path),
        "resume_bytes": len(resume_bytes),
        "next": f".venv/bin/python scripts/ops/candidates.py --data-dir <root> import-intake {record_path}",
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
