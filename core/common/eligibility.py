"""Posting-level eligibility scan: visa sponsorship, citizenship and clearance language.

Adapted from the eligibility-badge idea in Little AI Helper
(ritsth/job-autofill-extension): read the posting text the driver has already
fetched and classify whether the employer explicitly refuses sponsorship or
demands citizenship / a security clearance — before an attempt is spent.

Report-only by default: every scan is appended to ``logs/eligibility_scan.jsonl``
so the dashboard and the operator can see what was filtered. Set
``MK_ELIGIBILITY_SKIP=1`` to make ATS drivers skip postings whose verdict is
``no_sponsorship`` or ``citizenship_or_clearance_required``.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

# Ordered: negative sponsorship first (conservative), then citizenship/clearance,
# then an explicit offer of sponsorship.
_NEGATIVE_RES = (
    re.compile(r"\b(?:no|not|without)\s+(?:visa\s+|employment\s+|work\s+)?sponsor\w*", re.I),
    re.compile(r"\bsponsor\w*\s+(?:is\s+|are\s+)?not\s+(?:available|offered|provided)\b", re.I),
    re.compile(r"\b(?:unable|not\s+able|cannot|can\s+not|can't|will\s+not|won't|do\s+not|don't|does\s+not|doesn't)\s+(?:[a-z]+\s+){0,5}sponsor\b", re.I),
    re.compile(r"\bwithout\s+(?:requiring\s+|needing\s+)?(?:visa\s+|employment\s+)?sponsorship\b", re.I),
    re.compile(r"\bmust\s+(?:be\s+(?:legally\s+)?authori[sz]ed|have\s+(?:the\s+)?(?:unrestricted\s+)?right)\s+to\s+work\b[^.]{0,80}\bwithout\b", re.I),
    re.compile(r"\bsponsorship\s+(?:is\s+)?not\s+(?:available|provided|offered)\b", re.I),
)
_CLEARANCE_RES = (
    re.compile(r"\b(?:must\s+be\s+(?:a\s+)?(?:us|u\.s\.|united\s+states)\s+citizen|us\s+citizenship\s+(?:is\s+)?required|citizenship\s+required|u\.s\.\s+citizenship\b)", re.I),
    re.compile(r"\b(?:active\s+)?security\s+clearance\s+(?:is\s+)?required\b|\bmust\s+(?:hold|possess|have|obtain)\s+(?:an?\s+)?(?:active\s+)?(?:security\s+)?clearance\b|\bability\s+to\s+obtain\s+(?:a\s+)?(?:security\s+)?clearance\b", re.I),
    re.compile(r"\b(top\s+secret|ts/sci|secret\s+clearance|public\s+trust\s+clearance)\b", re.I),
    re.compile(r"\b(?:must\s+be\s+)?(?:a\s+)?(?:us|u\.s\.)\s+person\b|\bitar\b", re.I),
)
_POSITIVE_RES = (
    re.compile(r"\b(?:we\s+)?(?:offer|provide|can\s+sponsor|will\s+sponsor|sponsor)\s+(?:visa\s+|work\s+visa\s+|h-?1b\s+)?sponsorship\b", re.I),
    re.compile(r"\bvisa\s+sponsorship\s+(?:is\s+)?(?:available|provided|offered|supported)\b", re.I),
    re.compile(r"\bsponsorship\s+(?:is\s+)?(?:available|provided|offered)\b", re.I),
    re.compile(r"\b(?:relocation|visa)\s+(?:and\s+visa\s+)?support\b", re.I),
    re.compile(r"\b(?:we|company)\s+sponsor\w*\s+(?:work\s+)?visas?\b", re.I),
)


def _evidence(text: str, match: re.Match[str]) -> str:
    start = max(0, match.start() - 80)
    end = min(len(text), match.end() + 80)
    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    return snippet[:220]


def scan_text(text: str) -> dict[str, Any]:
    """Classify posting text into an eligibility verdict with matched evidence."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return {"verdict": "unknown", "signals": []}

    def _collect(patterns: tuple[re.Pattern[str], ...], verdict: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for rx in patterns:
            m = rx.search(clean)
            if m:
                out.append({"verdict": verdict, "match": m.group(0)[:120], "evidence": _evidence(clean, m)})
        return out

    for patterns, verdict in (
        (_NEGATIVE_RES, "no_sponsorship"),
        (_CLEARANCE_RES, "citizenship_or_clearance_required"),
        (_POSITIVE_RES, "sponsorship_offered"),
    ):
        signals = _collect(patterns, verdict)
        if signals:
            return {"verdict": verdict, "signals": signals}
    return {"verdict": "unknown", "signals": []}


def should_skip(result: dict[str, Any] | None) -> bool:
    """True only when MK_ELIGIBILITY_SKIP=1 and the verdict is a hard restriction."""
    if os.environ.get("MK_ELIGIBILITY_SKIP") != "1":
        return False
    verdict = str((result or {}).get("verdict") or "")
    return verdict in ("no_sponsorship", "citizenship_or_clearance_required")


def scan_page(
    page: Any,
    job_url: str = "",
    company: str = "",
    title: str = "",
    log_path: str | None = "logs/eligibility_scan.jsonl",
) -> dict[str, Any]:
    """Read the posting text from a Playwright page, classify it and log the result."""
    text = ""
    try:
        text = str(page.locator("body").first.inner_text(timeout=2000) or "")[:12000]
    except Exception:
        text = ""
    result = scan_text(text)
    result.update({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "url": job_url, "company": company, "title": title})
    if log_path:
        try:
            p = Path(log_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: result.get(k) for k in ("at", "url", "company", "title", "verdict", "signals")}, ensure_ascii=False) + "\n")
        except Exception:
            pass
    return result
