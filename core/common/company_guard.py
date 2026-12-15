"""One application per company — never apply to the same company twice.

Standing rule (2026-12-15): when a company already has one application in the ledger
(any role, any platform, any day), every other role at that company is skipped with
reason ``company_already_applied``. A company is counted once; if it has several open
roles, only the first one is ever applied to.

Counts as an application:
  * ``status == "submitted"`` — a confirmed submission;
  * an ambiguous submit outcome that probably landed (``captcha_after_submit``,
    ``ashby_unknown_result_after_submit``, ``ashby_no_confirmation``,
    ``unknown_result_after_submit``, ``timeout_after_submit``) — retrying there risks a
    real duplicate application.

Company names are normalised (case, punctuation, parentheticals, legal suffixes such as
Inc/LLC/Ltd/Corp) so "Acme, Inc.", "ACME LLC" and "Acme (Remote)" are one company.
"""

from __future__ import annotations

import csv
import re
import threading
from pathlib import Path

BLOCK_REASON = "company_already_applied"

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
    "pte", "srl", "oy", "ab",
}

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[int, int, set[str]]] = {}


def normalize_company(name: str) -> str:
    """Lowercase, strip punctuation/parentheticals/legal suffixes so name variants match."""
    text = (name or "").strip().lower()
    if not text:
        return ""
    text = re.sub(r"\s*\([^)]*\)\s*", " ", text)  # "(Remote)", "(via ZipRecruiter)" etc.
    text = re.sub(r"\s*[-–—|/]\s*", " ", text)
    text = re.sub(r"[^a-z0-9\s&]", " ", text)
    tokens = [t for t in text.split() if t]
    if tokens and tokens[0] == "the":
        tokens = tokens[1:]
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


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
