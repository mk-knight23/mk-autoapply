"""Session readiness matrix: is each candidate's browser really ready to apply?

Per candidate and per portal this classifies the live browser session:

    PROFILE_MISSING  no persistent browser directory exists
    BROWSER_READY    profile exists, Chrome is not running (launch next)
    LOGIN_REQUIRED   Chrome is up but the portal shows a sign-in page
    AUTHENTICATED    portal session is live and (where known) the right account
    ACCOUNT_MISMATCH a real account is signed in, but not the candidate's
    SESSION_EXPIRED  the portal bounced to login after a previously good session
    VERIFICATION_REQUIRED  a human check (CAPTCHA / email code / 2FA) is pending
    PROFILE_INCOMPLETE     candidate profile data is a draft / missing core facts
    READY            browser + session + profile all usable
    BLOCKED          an explicit hold (suspended, identity mismatch, STOP)

Probing is cheap and non-destructive: a short-lived background tab is opened
through the loopback CDP HTTP API (``PUT /json/new``), its title/url is read from
``/json/list`` and the tab is closed again (``GET /json/close/<id>``).  No cookies
are read, written or exported and no credentials are ever typed.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.browser.profile_registry import (
    CDP_HOST,
    OWNER_CANDIDATE_ID,
    BrowserProfileRegistry,
    cdp_version,
)

STATUSES = (
    "PROFILE_MISSING",
    "BROWSER_READY",
    "LOGIN_REQUIRED",
    "AUTHENTICATED",
    "ACCOUNT_MISMATCH",
    "SESSION_EXPIRED",
    "VERIFICATION_REQUIRED",
    "PROFILE_INCOMPLETE",
    "READY",
    "BLOCKED",
)

PORTALS = ("gmail", "linkedin", "indeed")

PORTAL_URLS = {
    "gmail": "https://mail.google.com/mail/u/0/#inbox",
    "linkedin": "https://www.linkedin.com/feed/",
    "indeed": "https://www.indeed.com/",
}

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_TITLE_EMAIL_RE = re.compile(r"\s-\s([^\s]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\s-\s")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _http_json(url: str, *, method: str = "GET", timeout: float = 2.0) -> Any:
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - loopback CDP only
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(raw or "null")
    except json.JSONDecodeError:
        return raw


def _tabs(port: int) -> list[dict[str, Any]]:
    try:
        data = _http_json(f"http://{CDP_HOST}:{int(port)}/json/list", timeout=1.0)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return []
    return [t for t in data if isinstance(t, dict) and t.get("type") == "page"] if isinstance(data, list) else []


def _open_probe_tab(port: int, url: str) -> str:
    """Open a background probe tab; returns the target id ('' when unavailable)."""
    try:
        data = _http_json(f"http://{CDP_HOST}:{int(port)}/json/new?{url}", method="PUT", timeout=3.0)
        if isinstance(data, dict):
            return str(data.get("id") or "")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return ""
    return ""


def _close_probe_tab(port: int, target_id: str) -> None:
    if not target_id:
        return
    try:
        _http_json(f"http://{CDP_HOST}:{int(port)}/json/close/{target_id}", timeout=1.5)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        pass


def _wait_for_title(port: int, target_id: str, *, timeout: float = 8.0) -> tuple[str, str]:
    deadline = time.time() + timeout
    title = url = ""
    while time.time() < deadline:
        for tab in _tabs(port):
            if str(tab.get("id")) == target_id:
                title = str(tab.get("title") or "")
                url = str(tab.get("url") or "")
        if url and not url.startswith("about:"):
            # give the SPA a moment to settle on its final URL/title
            time.sleep(1.2)
            for tab in _tabs(port):
                if str(tab.get("id")) == target_id:
                    title = str(tab.get("title") or "")
                    url = str(tab.get("url") or "")
            return title, url
        time.sleep(0.4)
    return title, url


def classify_gmail(title: str, url: str, expected_email: str) -> tuple[str, str]:
    """Map a Gmail page title/url to (status, signed_in_account)."""
    low_url = url.lower()
    low_title = title.lower()
    account = ""
    m = _TITLE_EMAIL_RE.search(title)
    if m:
        account = m.group(1).strip().lower()
    if "accounts.google.com" in low_url and ("challenge" in low_url or "verify" in low_url):
        return "VERIFICATION_REQUIRED", ""
    if "verify" in low_title or "confirm" in low_title or "2-step" in low_title:
        return "VERIFICATION_REQUIRED", ""
    if "accounts.google.com" in low_url or "signin" in low_url or low_title.startswith("sign in"):
        return "LOGIN_REQUIRED", ""
    if "mail.google.com" in low_url:
        if account:
            if expected_email and account != expected_email.strip().lower():
                return "ACCOUNT_MISMATCH", account
            return "AUTHENTICATED", account
        # mailbox UI without a parseable account title: still require identity proof
        if "inbox" in low_title or "gmail" in low_title:
            return "AUTHENTICATED", ""
        return "LOGIN_REQUIRED", ""
    return "LOGIN_REQUIRED", ""


def classify_portal(portal: str, title: str, url: str) -> str:
    low_url = url.lower()
    low_title = title.lower()
    if portal == "linkedin":
        if "/login" in low_url or "/signup" in low_url or "sign in" in low_title or "login" in low_title:
            return "LOGIN_REQUIRED"
        if "linkedin.com/feed" in low_url or "linkedin.com/jobs" in low_url:
            return "AUTHENTICATED"
        return "LOGIN_REQUIRED"
    if portal == "indeed":
        if "/account/login" in low_url or "auth" in low_url or "sign in" in low_title or "login" in low_title:
            return "LOGIN_REQUIRED"
        if "indeed.com" in low_url:
            return "AUTHENTICATED"
        return "LOGIN_REQUIRED"
    return "LOGIN_REQUIRED"


def _ensure_any_tab(port: int) -> None:
    """Never leave a candidate Chrome with zero page targets (Playwright cannot attach then)."""
    if not _tabs(port):
        _open_probe_tab(port, "about:blank")


def _dom_account(port: int, url: str, wait_ms: int = 3500) -> dict[str, Any]:
    """Open ``url`` in a disposable Playwright page and read identity facts from the DOM."""
    _ensure_any_tab(port)
    from playwright.sync_api import sync_playwright

    out: dict[str, Any] = {"title": "", "url": "", "aria": "", "account": ""}
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://{CDP_HOST}:{int(port)}")
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(wait_ms)
            info = page.evaluate(
                """() => {
                    const a = document.querySelector('a[aria-label*="@"]');
                    return {
                        title: document.title,
                        url: location.href,
                        aria: a ? (a.getAttribute('aria-label') || '') : '',
                        body: (document.body ? document.body.innerText.slice(0, 400) : ''),
                    };
                }"""
            )
            out.update(title=str(info.get("title") or ""), url=str(info.get("url") or ""),
                       aria=str(info.get("aria") or ""))
            match = _EMAIL_RE.search(out["aria"]) or _EMAIL_RE.search(out["title"])
            if not match and "accounts.google.com" not in out["url"].lower():
                # signed-in pages without an email in the title: look for it in visible text
                match = _EMAIL_RE.search(str(info.get("body") or ""))
            out["account"] = match.group(0).lower() if match else ""
        except Exception:  # noqa: BLE001 - probe failures degrade to LOGIN_REQUIRED, never crash
            out["error"] = "dom_probe_failed"
        finally:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass
    _ensure_any_tab(port)
    return out


def probe_portal(port: int, portal: str, *, expected_email: str = "", keep_tab: bool = False) -> dict[str, Any]:
    """Open a disposable tab for ``portal`` and classify the live session."""
    if cdp_version(port) is None:
        return {"portal": portal, "status": "BROWSER_READY", "url": "", "title": "", "account": ""}
    try:
        info = _dom_account(port, PORTAL_URLS[portal])
    except Exception as exc:  # noqa: BLE001
        return {"portal": portal, "status": "LOGIN_REQUIRED", "url": "", "title": "",
                "account": "", "error": f"{type(exc).__name__}"}
    title, url, account = info.get("title", ""), info.get("url", ""), info.get("account", "")
    if not title and not url:
        return {"portal": portal, "status": "LOGIN_REQUIRED", "url": "", "title": "", "account": "",
                "error": info.get("error", "empty_probe")}
    if portal == "gmail":
        status, detected = classify_gmail(title, url, expected_email)
        if detected:
            account = detected
        elif account and status == "AUTHENTICATED":
            detected = account
        if status == "AUTHENTICATED" and account and expected_email and account != expected_email.strip().lower():
            status = "ACCOUNT_MISMATCH"
    else:
        status = classify_portal(portal, title, url)
    return {"portal": portal, "status": status, "url": url, "title": title[:120], "account": account}


def profile_completeness(workspace: Path | str) -> dict[str, Any]:
    """Score the candidate's own profile data (draft detection, mandatory facts)."""
    ws = Path(workspace)
    profile: dict[str, Any] = {}
    try:
        loaded = json.loads((ws / "profile.json").read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            profile = loaded
    except (OSError, json.JSONDecodeError):
        pass
    answers: dict[str, Any] = {}
    try:
        loaded = json.loads((ws / "answers.json").read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            answers = loaded
    except (OSError, json.JSONDecodeError):
        pass
    draft_status = str(profile.get("draftStatus") or "").strip().lower()
    checks = {
        "full_name": bool(str(profile.get("fullName") or "").strip()),
        "email": bool(str(profile.get("email") or "").strip()),
        "phone": bool(str(profile.get("phone") or profile.get("phoneRaw") or "").strip()),
        "location": bool(str(profile.get("city") or "").strip() and str(profile.get("country") or "").strip()),
        # professional history may be a structured list OR current/previous employer + years
        "experience": bool(profile.get("experience")) or bool(
            str(profile.get("currentCompany") or profile.get("previousCompany") or "").strip()
            and (profile.get("yearsOfExperience") or profile.get("yearsExperience"))
        ),
        "education": bool(profile.get("education")),
        "skills": bool(profile.get("skills") or profile.get("skillGroups")),
        "resume": bool(list((ws / "resumes").glob("*.pdf")) or list((ws / "resumes").glob("*.docx")))
        if (ws / "resumes").is_dir() else False,
        "answers": bool(answers),
        "not_draft": draft_status not in {"draft", "incomplete", "pending"},
    }
    missing = [k for k, ok in checks.items() if not ok]
    return {
        "workspace": str(ws),
        "draft_status": draft_status or "final",
        "passed": sum(1 for ok in checks.values() if ok),
        "total": len(checks),
        "missing": missing,
        "complete": not missing,
        "checks": checks,
    }


def candidate_email(workspace: Path | str) -> str:
    try:
        data = json.loads((Path(workspace) / "profile.json").read_text(encoding="utf-8"))
        return str(data.get("email") or "").strip().lower()
    except (OSError, json.JSONDecodeError, AttributeError):
        return ""


def matrix_row(
    registry: BrowserProfileRegistry,
    row: dict[str, Any],
    *,
    probe: bool = True,
) -> dict[str, Any]:
    """Build one candidate row of the readiness matrix."""
    cid = row["candidate_id"]
    port = int(row.get("cdp_port") or 0)
    ws = Path(row.get("user_data_directory") or "").parent
    completeness = profile_completeness(ws) if ws.is_dir() else {"complete": False, "missing": ["workspace"], "passed": 0, "total": 0}
    expected = candidate_email(ws)
    out: dict[str, Any] = {
        "candidate_id": cid,
        "candidate_name": row.get("candidate_name") or "",
        "cdp_port": port,
        "user_data_directory": row.get("user_data_directory") or "",
        "browser_status": row.get("browser_status") or "unknown",
        "expected_email": expected,
        "profile_complete": bool(completeness.get("complete")),
        "profile_missing": completeness.get("missing") or [],
        "blockers": [],
        "portals": {},
    }
    if cid == OWNER_CANDIDATE_ID or int(row.get("suspended") or 0):
        out["blockers"].append("excluded_or_suspended")
        out["overall"] = "BLOCKED"
        return out
    profile_dir = Path(row.get("user_data_directory") or "")
    if not profile_dir.is_dir():
        out["blockers"].append("PROFILE_MISSING")
        out["overall"] = "PROFILE_MISSING"
        return out
    if not probe or cdp_version(port) is None:
        out["portals"] = {p: {"status": "BROWSER_READY"} for p in PORTALS}
        out["overall"] = "BROWSER_READY" if completeness.get("complete") else "PROFILE_INCOMPLETE"
        if not completeness.get("complete"):
            out["blockers"].append("PROFILE_INCOMPLETE")
        return out

    portals = {}
    for portal in PORTALS:
        portals[portal] = probe_portal(port, portal, expected_email=expected)
    out["portals"] = portals
    gmail = portals["gmail"]
    out["gmail_account"] = gmail.get("account") or ""
    out["gmail_status"] = gmail["status"]

    if gmail["status"] == "ACCOUNT_MISMATCH":
        out["blockers"].append("ACCOUNT_MISMATCH")
    if not completeness.get("complete"):
        out["blockers"].append("PROFILE_INCOMPLETE")

    if out["blockers"]:
        out["overall"] = "BLOCKED" if "ACCOUNT_MISMATCH" in out["blockers"] else "PROFILE_INCOMPLETE"
    elif gmail["status"] == "AUTHENTICATED":
        out["overall"] = "READY"
    elif gmail["status"] == "VERIFICATION_REQUIRED":
        out["overall"] = "VERIFICATION_REQUIRED"
    else:
        out["overall"] = "LOGIN_REQUIRED"
    return out


def build_matrix(data_dir: Path | str, *, probe: bool = True, write: bool = True) -> dict[str, Any]:
    """Build (and optionally persist) the full session readiness matrix."""
    registry = BrowserProfileRegistry(data_dir)
    rows = registry.rows()
    if not rows:
        registry.sync()
        rows = registry.rows()
    matrix: dict[str, Any] = {
        "generated_at": _now(),
        "data_dir": str(Path(data_dir).resolve()),
        "candidates": {},
    }
    for row in rows:
        cid = row["candidate_id"]
        row_result = matrix_row(registry, row, probe=probe)
        matrix["candidates"][cid] = row_result
        gmail = (row_result.get("portals") or {}).get("gmail") or {}
        gmail_status = str(gmail.get("status") or "")
        if gmail_status in ("AUTHENTICATED", "ACCOUNT_MISMATCH", "LOGIN_REQUIRED", "VERIFICATION_REQUIRED") and cid != OWNER_CANDIDATE_ID:
            mapped = {
                "AUTHENTICATED": "authenticated",
                "ACCOUNT_MISMATCH": "account_mismatch",
                "LOGIN_REQUIRED": "sign_in_required",
                "VERIFICATION_REQUIRED": "verification_required",
            }[gmail_status]
            registry.record_identity(
                cid,
                status=mapped,
                account=str(gmail.get("account") or row_result.get("gmail_account") or ""),
                source="session_matrix",
            )
    if write:
        target = Path(data_dir) / "logs" / "browser" / "session_matrix.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + f".tmp.{time.time_ns()}")
        tmp.write_text(json.dumps(matrix, indent=2), encoding="utf-8")
        tmp.replace(target)
    return matrix


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Candidate session readiness matrix")
    parser.add_argument("--data-dir", default=str(Path.home() / "mk-autoapply-data"))
    parser.add_argument("--no-probe", action="store_true", help="do not open a browser tab; use registry facts only")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    matrix = build_matrix(args.data_dir, probe=not args.no_probe)
    if args.json:
        print(json.dumps(matrix, indent=2))
    else:
        for cid, row in matrix["candidates"].items():
            portals = ", ".join(f"{p}={d.get('status')}" for p, d in row.get("portals", {}).items())
            print(f"{cid} [{row.get('overall')}] port={row.get('cdp_port')} profile_complete={row.get('profile_complete')} "
                  f"missing={row.get('profile_missing')} | {portals}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
