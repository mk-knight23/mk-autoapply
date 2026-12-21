"""Small public-feed clients for the secondary ATS with real backlog.

Three feeds, each verified 2026-12-15 with ``curl_cffi impersonate="chrome124"``:

* **Breezy HR**   ``GET https://{host}/json`` → list of {id, name, url, published_date,
  location, company, type}
* **SmartRecruiters** ``GET https://api.smartrecruiters.com/v1/companies/{company}/postings``
  → {totalFound, content: [{id, name, releasedDate, location, ref, company}]}
* **BambooHR**    ``GET https://{host}/careers/list`` → {meta, result: [{id,
  jobOpeningName, location, employmentStatusLabel, isRemote, ...}]}
"""

from __future__ import annotations

from typing import Any

from curl_cffi import requests as cr


def _get(url: str, timeout: int = 25) -> Any:
    r = cr.get(url, impersonate="chrome124", timeout=timeout, headers={"Accept": "application/json"})
    if r.status_code != 200:
        return None
    try:
        return r.json()
    except Exception:
        return None


# ---------- Breezy HR ----------

def breezy_feed(host: str) -> list[dict[str, str]]:
    """Fetch a Breezy board. ``host`` is the tenant name (e.g. ``certivo``) or a URL."""
    h = host.replace("https://", "").replace("http://", "").split("/")[0].strip()
    if "." not in h:
        h = f"{h}.breezy.hr"
    data = _get(f"https://{h}/json")
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for it in data:
        title = str(it.get("name") or "").strip()
        url = str(it.get("url") or "").strip()
        if not title or not url:
            continue
        out.append({
            "ats": "breezy",
            "job_id": str(it.get("id") or "").strip(),
            "title": title,
            "company": str((it.get("company") or {}).get("name") if isinstance(it.get("company"), dict) else it.get("company") or h).strip(),
            "url": url,
            "location": str((it.get("location") or {}).get("name") if isinstance(it.get("location"), dict) else it.get("location") or "").strip()[:120],
            "posted_at": str(it.get("published_date") or ""),
        })
    return out


# ---------- SmartRecruiters ----------

def smartrecruiters_feed(company: str, limit: int = 100) -> list[dict[str, str]]:
    data = _get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit={int(limit)}")
    if not isinstance(data, dict):
        return []
    out: list[dict[str, str]] = []
    for it in data.get("content") or []:
        title = str(it.get("name") or "").strip()
        jid = str(it.get("id") or "").strip()
        url = f"https://jobs.smartrecruiters.com/{company}/{jid}" if jid else str(it.get("ref") or "").strip()
        if not title or not jid:
            continue
        loc = it.get("location") or {}
        out.append({
            "ats": "smartrecruiters",
            "job_id": jid,
            "title": title,
            "company": str((it.get("company") or {}).get("name") or company).strip(),
            "url": url,
            "location": ", ".join(str(loc.get(k) or "") for k in ("city", "region", "country")).strip(", ")[:120],
            "posted_at": str(it.get("releasedDate") or ""),
        })
    return out


# ---------- BambooHR ----------

def bamboohr_feed(host: str) -> list[dict[str, str]]:
    h = host.replace("https://", "").replace("http://", "").split("/")[0].strip()
    if "." not in h:
        h = f"{h}.bamboohr.com"
    data = _get(f"https://{h}/careers/list")
    if not isinstance(data, dict):
        return []
    out: list[dict[str, str]] = []
    for it in data.get("result") or []:
        title = str(it.get("jobOpeningName") or "").strip()
        jid = str(it.get("id") or "").strip()
        if not title or not jid:
            continue
        loc = it.get("location") or {}
        out.append({
            "ats": "bamboohr",
            "job_id": jid,
            "title": title,
            "company": h.split(".")[0],
            "url": f"https://{h}/careers/{jid}",
            "location": ", ".join(str(loc.get(k) or "") for k in ("city", "state")).strip(", ")[:120],
            "posted_at": "",
        })
    return out
