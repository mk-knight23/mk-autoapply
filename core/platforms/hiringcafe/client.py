"""HiringCafe discovery through its official MCP endpoint.

HiringCafe exposes a documented read-only MCP server at
``https://hiringcafe.com/api/mcp`` (JSON-RPC 2.0 over POST). It is the only
programmatic surface that answers: the HTML job pages sit behind a Cloudflare
browser check, while ``tools/call`` on the MCP endpoint returns structured
markdown for search results and job details.

Verified 2026-12-15:
  * ``tools/list`` → ``search_jobs`` (search, location, workplace_types,
    employment_types, seniority_levels, posted_within_days, limit, …) and
    ``get_job_details`` (job_id). Only ``search_jobs`` is wired in this client;
    ``get_job_details`` is not implemented yet. The client is a standalone
    discovery script — it is not connected to the runner.
  * A plain ``urllib`` request gets HTTP 403; ``curl_cffi`` with
    ``impersonate="chrome124"`` gets 200 — the endpoint is TLS-fingerprint gated
    exactly like SimplyHired's.
  * MCP never submits; it only discovers. Employer destinations are resolved
    separately, so nothing here touches an application.
"""

from __future__ import annotations

import re
from typing import Any

from curl_cffi import requests as cr

MCP_URL = "https://hiringcafe.com/api/mcp"

_FIELD_RE = re.compile(r"^-\s+\*\*(?P<key>[^*]+?):\*\*\s*(?P<val>.*)$")
_ENTRY_RE = re.compile(r"^###\s+\[(?P<title>[^\]]+)\]\((?P<url>[^)]+)\)\s*$")
_COMPANY_RE = re.compile(r"^\*\*(?P<company>[^*]+)\*\*\s*$")


def _call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """One JSON-RPC call to the HiringCafe MCP endpoint."""
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params:
        body["params"] = params
    resp = cr.post(MCP_URL, json=body, impersonate="chrome124", timeout=30,
                   headers={"Accept": "application/json, text/event-stream"})
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"HiringCafe MCP error: {data['error']}")
    return data


def parse_search_markdown(text: str) -> list[dict[str, str]]:
    """Parse the markdown returned by ``search_jobs`` into records.

    Shape: ``### [Title](url)`` / ``**Company**`` / ``- **Field:** value`` lines,
    entries separated by ``---``.
    """
    out: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        m = _ENTRY_RE.match(line)
        if m:
            if cur:
                out.append(cur)
            cur = {"title": m.group("title").strip(), "url": m.group("url").strip(),
                   "company": "", "location": "", "workplace": "", "compensation": "",
                   "employment_type": "", "seniority": "", "posted_at": "", "job_id": ""}
            continue
        if cur is None:
            continue
        cm = _COMPANY_RE.match(line)
        if cm and not cur["company"]:
            cur["company"] = cm.group("company").strip()
            continue
        fm = _FIELD_RE.match(line)
        if fm:
            key = fm.group("key").strip().lower()
            val = fm.group("val").strip()
            if key == "location":
                cur["location"] = val
            elif key == "workplace":
                cur["workplace"] = val
            elif key == "compensation":
                cur["compensation"] = val
            elif key == "employment type":
                cur["employment_type"] = val
            elif key == "seniority":
                cur["seniority"] = val
            elif key == "posted":
                cur["posted_at"] = val
            elif key == "job id":
                cur["job_id"] = val
    if cur:
        out.append(cur)
    return [r for r in out if r.get("job_id") and r.get("url")]


def search_jobs(
    search: str = "",
    location: str = "",
    posted_within_days: int | None = None,
    limit: int = 50,
    workplace_types: list[str] | None = None,
    employment_types: list[str] | None = None,
    seniority_levels: list[str] | None = None,
) -> list[dict[str, str]]:
    """Search live HiringCafe postings and return parsed records."""
    args: dict[str, Any] = {}
    if search:
        args["search"] = search
    if location:
        args["location"] = location
    if posted_within_days:
        args["posted_within_days"] = int(posted_within_days)
    if limit:
        args["limit"] = int(limit)
    if workplace_types:
        args["workplace_types"] = workplace_types
    if employment_types:
        args["employment_types"] = employment_types
    if seniority_levels:
        args["seniority_levels"] = seniority_levels

    data = _call("tools/call", {"name": "search_jobs", "arguments": args})
    content = (data.get("result") or {}).get("content") or []
    text = next((c.get("text", "") for c in content if c.get("type") == "text"), "")
    return parse_search_markdown(text)
