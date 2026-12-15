"""One application per company — never apply to the same company twice.

Standing rule (2026-12-15): when a company already has one application in the ledger
(any role, any platform, any day), every other role at that company is skipped with
reason ``company_already_applied``. A company is counted once; if it has several open
roles, only the first one is ever applied to.

Two layers enforce it:
  1. the ledger check (``applied_companies``) — a confirmed ``submitted`` row, or an
     ambiguous submit outcome that probably landed (``captcha_after_submit``,
     ``ashby_unknown_result_after_submit``, ``ashby_no_confirmation``,
     ``unknown_result_after_submit``, ``timeout_after_submit``);
  2. a cross-process claim file (``<csv dir>/logs/company_claims/<key>.json``) taken right
     before an application attempt, so two runners working the same company at the same
     moment cannot both submit ("company_in_progress" for the loser; the claim expires
     after 30 min or when the run releases it).

Company names are normalised aggressively so variants collapse to one key: case,
punctuation, parentheticals, legal suffixes (Inc/LLC/Ltd/Corp/PBC…), trailing digits and
whitespace are removed — "Acme, Inc.", "ACME LLC" and "Acme (Remote)" are one company,
and "Scale AI" equals "Scaleai".
"""

from __future__ import annotations

import csv
import json
import os
import re
import threading
import time
from pathlib import Path

BLOCK_REASON = "company_already_applied"
IN_PROGRESS_REASON = "company_in_progress"
CLAIM_TTL_SECONDS = 30 * 60

# Same set as scripts/ops/exclude_ambiguous.py — "the submit click probably landed".
_AMBIGUOUS_REASONS = {
    "captcha_after_submit",
    "ashby_unknown_result_after_submit",
    "ashby_no_confirmation",
    "unknown_result_after_submit",
    "timeout_after_submit",
}

_LEGAL_SUFFIXES = {
    "inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co",
    "company", "plc", "gmbh", "pvt", "private", "llp", "lp", "sa", "ag", "nv", "bv",
    "pte", "srl", "oy", "ab", "pbc", "pc",
}

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[int, int, set[str]]] = {}


def normalize_company(name: str) -> str:
    """Collapse a company name to a key ("Scale AI" == "Scaleai" == "SCALE-AI, Inc.")."""
    text = (name or "").strip().lower()
    if not text:
        return ""
    text = re.sub(r"\s*\([^)]*\)\s*", " ", text)  # "(Remote)", "(via ZipRecruiter)" etc.
    text = re.sub(r"\s*[-–—|/&]\s*", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    tokens = [t for t in text.split() if t]
    if tokens and tokens[0] == "the":
        tokens = tokens[1:]
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    if tokens:
        tokens[-1] = re.sub(r"\d+$", "", tokens[-1]) or tokens[-1]  # Talkdesk2 -> talkdesk
    return "".join(tokens)


def _counts_as_applied(row: dict[str, str]) -> bool:
    status = (row.get("status") or "").strip().lower()
    reason = (row.get("reason") or "").strip().lower()
    if status == "submitted":
        return True
    return reason in _AMBIGUOUS_REASONS


def applied_companies(csv_path: str | Path = "applications.csv") -> set[str]:
    """Normalised companies that already have an application (cached by file mtime/size)."""
    path = Path(csv_path)
    key = str(path.resolve()) if path.exists() else str(path)
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return set()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] == stamp[0] and cached[1] == stamp[1]:
            return set(cached[2])
    companies: set[str] = set()
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if not _counts_as_applied(row):
                    continue
                name = normalize_company(row.get("company") or "")
                if name:
                    companies.add(name)
    except OSError:
        return set()
    with _CACHE_LOCK:
        _CACHE[key] = (stamp[0], stamp[1], companies)
    return set(companies)


def clear_company_cache() -> None:
    """Drop the memoised company set (tests)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def is_company_applied(company: str, csv_path: str | Path = "applications.csv") -> bool:
    """True when ``company`` already has an application in the ledger."""
    norm = normalize_company(company)
    if not norm:
        return False
    return norm in applied_companies(csv_path)


def guard_reason(company: str, csv_path: str | Path = "applications.csv") -> str:
    """Return ``company_already_applied`` when the company is used up, else ''."""
    return BLOCK_REASON if is_company_applied(company, csv_path) else ""


# --------------------------------------------------------------------------- claims


def _claim_dir(csv_path: str | Path) -> Path:
    return Path(csv_path).parent / "logs" / "company_claims"


def _claim_path(company: str, csv_path: str | Path) -> Path | None:
    norm = normalize_company(company)
    if not norm:
        return None
    return _claim_dir(csv_path) / f"{norm}.json"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return True


def claim_company(
    company: str,
    csv_path: str | Path = "applications.csv",
    owner: str = "",
    ttl_seconds: float = CLAIM_TTL_SECONDS,
) -> bool:
    """Atomically claim a company for one application attempt (cross-process).

    Returns True when this process holds the claim (re-entrant within the same pid).
    A claim whose owner pid is dead or that is older than ``ttl_seconds`` is reclaimed.
    """
    path = _claim_path(company, csv_path)
    if path is None:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    for _attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                info = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                info = {}
            pid = info.get("pid")
            ts = float(info.get("ts") or 0)
            if pid == os.getpid():
                return True
            if pid and _pid_alive(int(pid)) and (time.time() - ts) < ttl_seconds:
                return False
            try:
                path.unlink()
            except OSError:
                pass
            continue
        try:
            os.write(fd, json.dumps({"pid": os.getpid(), "owner": owner, "ts": time.time()}).encode())
        finally:
            os.close(fd)
        return True
    return False


def release_company(company: str, csv_path: str | Path = "applications.csv") -> None:
    """Release a claim held by this process (after a non-submitted outcome)."""
    path = _claim_path(company, csv_path)
    if path is None:
        return
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if info.get("pid") != os.getpid():
            return
    except (OSError, json.JSONDecodeError):
        pass
    try:
        path.unlink()
    except OSError:
        pass


def claim_for_application(
    company: str,
    csv_path: str | Path = "applications.csv",
    owner: str = "",
) -> str:
    """Full guard: '' when this runner may apply, else the skip reason.

    Returns ``company_already_applied`` (ledger has an application),
    ``company_in_progress`` (another live runner holds the claim), or '' when the claim
    was acquired (the caller must ``release_company`` if the attempt does not submit).
    """
    reason = guard_reason(company, csv_path)
    if reason:
        return reason
    if not claim_company(company, csv_path=csv_path, owner=owner):
        return IN_PROGRESS_REASON
    return ""
