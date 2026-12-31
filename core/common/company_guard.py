"""Company-level duplicate guard.

Policy (2026-12-23, owner-approved "attempted-retry"): a company is permanently closed
only when the ledger has **submission evidence** for it (``submitted``,
``submission_unknown``, ``needs_review``, ambiguous submit outcome, or a portal
``already_applied`` skip). Earlier form attempts that never reached a submission
(non-ambiguous ``skipped`` / ``failed`` rows) no longer block the company — they are
safe to retry because history proves no application was submitted.

Requisition-level checks (platform job id, canonical URL, ATS requisition id,
company+normalised title) still block the same opening listed on another portal.
Claims are per COMPANY (one live claim file per company), so two runners cannot open
two different roles at the same company concurrently.

Company identity is checked by every identifier available (any match blocks):

  1. normalised company name ("Scale AI" == "Scaleai" == "SCALE-AI, Inc.");
  2. the company's domain from the application URL or ``company_domain``
     ("https://careers.stripe.com/..." → ``dom:stripe.com``);
  3. the ATS slug embedded in the application URL
     (``boards.greenhouse.io/stripe/...``, ``jobs.lever.co/stripe/...``,
     ``jobs.ashbyhq.com/stripe/...``, ``apply.workable.com/stripe/...`` →
     ``name:stripe``), which matches the company name as well.

On top of that the requisition-level checks (platform job id, canonical URL, ATS
requisition id, company+normalised title) still block the same opening listed on another
portal — so the same company cannot slip through under a different spelling either.

Claims are per COMPANY (one live claim file per company), so two runners cannot open two
different roles at the same company concurrently. All claimants are company-level.
"""

from __future__ import annotations

import csv
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlparse

from core.common.public_listing import canonicalize_job_url

BLOCK_REASON = "company_already_applied"
ATTEMPTED_REASON = "company_already_attempted"
REQUISITION_REASON = "requisition_already_applied"
BLOCK_REASONS = frozenset({BLOCK_REASON, ATTEMPTED_REASON, REQUISITION_REASON})
IN_PROGRESS_REASON = "requisition_in_progress"
CLAIM_TTL_SECONDS = 30 * 60


def is_block_reason(reason: str) -> bool:
    """True when a guard reason is a permanent duplicate block (company or requisition)."""
    return str(reason or "") in BLOCK_REASONS

# Browser/tab infrastructure faults — the page could not be worked, so these failures do
# NOT count as "company opened" and do not burn the company.
_INFRA_FAILURE_MARKERS = (
    "target page, context or browser has been closed",
    "targetclosederror",
    "execution context was destroyed",
    "browsercontext.new_page",
    "browser has been closed",
    "page.goto: target page",
    "page.wait_for_timeout: target page",
    "locator.count: target page",
    "locator.get_attribute: target page",
    "locator.inner_text: target page",
    "page.evaluate: target page",
    "page.title: target page",
    "page.url: target page",
    "net::err_",
    "err_aborted",
    "err_connection",
    "err_timed_out",
    "err_name_not_resolved",
    "err_internet_disconnected",
)

# Discovery-level skips that never opened the employer's application form.
_NON_ATTEMPT_SKIPS = frozenset({
    "company_already_applied",
    "company_already_attempted",
    "requisition_already_applied",
    "company_in_progress",
    "requisition_in_progress",
    "red_qualification_blocker",
    "unavailable_offsite_ats",
    "portal_no_apply_control",
    "no_apply_button",
    "job_expired",
    "naukrigulf_expired",
    "naukrigulf_experience_mismatch",
})

# Same set as scripts/ops/exclude_ambiguous.py — "the submit click probably landed".
_AMBIGUOUS_REASONS = {
    "captcha_after_submit",
    "ashby_unknown_result_after_submit",
    "ashby_no_confirmation",
    "unknown_result_after_submit",
    "timeout_after_submit",
    "greenhouse_no_confirmation",
    "lever_no_confirmation",
    "workable_no_confirmation",
    "mygreenhouse_no_confirmation",
    "ziprecruiter_no_confirmation",
    "indeed_no_confirmation",
    "dice_no_confirmation",
    "builtin_no_confirmation",
    "linkedin_no_confirmation",
    "modal_incomplete_after_submit",
    "submit_click_intercepted",
}

_LEGAL_SUFFIXES = {
    "inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co",
    "company", "plc", "gmbh", "pvt", "private", "llp", "lp", "sa", "ag", "nv", "bv",
    "pte", "srl", "oy", "ab", "pbc", "pc",
}

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "ref", "referrer", "source", "trk", "trackingid", "clickid", "gclid", "fbclid",
    "lever-source", "lever-origin", "src",
}
_REQ_PARAMS = {"gh_jid", "jobid", "job_id", "jid", "ashby_job_id", "lever_id", "reqid", "requisitionid"}
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_NUMERIC_JOB_PATH_RE = re.compile(r"/(?:jobs?|positions?|openings?)/(?:[a-z0-9-]+/)?(\d{4,})(?:[-/]|$)")

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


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


def normalize_title(title: str) -> str:
    """Normalise a job title so the same opening listed on two boards collapses."""
    text = (title or "").lower()
    text = re.sub(r"\([^)]*\)", " ", text)  # "(Remote)", "(Full-time)"
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\b(remote|hybrid|onsite|on-site|in-office|united states|usa|us)\b", " ", text)
    text = re.sub(r"[^a-z0-9+#]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def canonical_url(url: str) -> str:
    """Host + path + non-tracking query, lowercase host (no www), no trailing slash."""
    return canonicalize_job_url(url, include_scheme=False)


_ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com", "bamboohr.com")
_ATS_EXTRA_HOSTS = (
    "myworkdayjobs.com", "workday.com", "teamtailor.com", "breezy.hr", "jobvite.com",
    "recruitee.com", "jazzhr.com", "applytojob.com", "personio.de", "personio.com",
    "successfactors.com", "sapsf.com", "sapsf.eu", "oraclecloud.com", "grnh.se", "icims.com",
)
_PORTAL_HOSTS = (
    "ziprecruiter.com", "indeed.com", "wellfound.com", "angel.co", "simplyhired.com",
    "glassdoor.com", "linkedin.com", "dice.com", "builtin.com", "hiring.cafe",
    "hiringcafe.com", "thehub.io", "naukrigulf.com", "remotive.com", "himalayas.app",
)
# Country variants of the aggregator portals (simplyhired.ca, glassdoor.co.uk, ...): the
# listing URL's host is the *portal*, never an employer identity, so it must not contribute
# a ``dom:<portal>`` key that would make every job on that portal look like the same company.
_PORTAL_HOST_PREFIXES = (
    "simplyhired.", "glassdoor.", "indeed.", "ziprecruiter.", "wellfound.", "linkedin.",
    "naukrigulf.", "dice.", "builtin.", "hiringcafe.", "hiring.cafe",
)
_SECOND_LEVEL_TLDS = {
    "co.uk", "org.uk", "com.au", "net.au", "co.in", "com.br", "co.nz", "co.jp",
    "com.sg", "co.za", "com.mx", "com.hk", "co.kr",
}
_ATS_PATH_SLUG_HOSTS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com",
)
_ATS_SUBDOMAIN_SLUG_HOSTS = (
    "myworkdayjobs.com", "teamtailor.com", "bamboohr.com", "icims.com", "recruitee.com",
    "personio.de", "personio.com", "breezy.hr",
)


def _root_domain(host: str) -> str:
    """Registered-domain approximation: last two labels (or three for co.uk/com.au/...)."""
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    parts = [p for p in h.split(".") if p]
    if len(parts) <= 2:
        return h
    if ".".join(parts[-2:]) in _SECOND_LEVEL_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def company_identifiers(company: str = "", url: str = "", company_domain: str = "") -> set[str]:
    """All identity keys for a company: normalised name, root domain, ATS slug.

    Any single shared identifier means "same company" (example: the Stripe application is
    recorded as company="Stripe" with url ``boards.greenhouse.io/stripe/jobs/123``; a later
    job with company="Stripe Payments" and url ``jobs.lever.co/stripe/abc`` yields
    ``name:stripe`` from the Lever slug and is therefore blocked too).
    """
    ids: set[str] = set()
    norm = normalize_company(company)
    if norm:
        ids.add(f"name:{norm}")
    raw = (url or "").strip()
    host = ""
    segs: list[str] = []
    query: dict[str, list[str]] = {}
    if raw:
        try:
            parsed = urlparse(raw if "://" in raw else "https://" + raw)
            host = (parsed.hostname or "").lower()
            segs = [s for s in (parsed.path or "").lower().split("/") if s]
            query = parse_qs(parsed.query or "")
        except Exception:
            pass
    dom = (company_domain or "").strip().lower()
    if dom:
        dom = re.sub(r"^https?://", "", dom).split("/")[0].strip().lower()
        if dom and not host:
            host = dom
    if host.startswith("www."):
        host = host[4:]

    if host:
        slug = ""
        if any(h in host for h in _ATS_PATH_SLUG_HOSTS):
            if "greenhouse.io" in host and segs and segs[0] == "embed":
                slug = (query.get("for") or [""])[0]
            elif (
                host != "my.greenhouse.io"
                and segs
                and segs[0] not in ("embed", "job-boards", "boards", "jobs", "careers", "view_job", "j", "oneclick-ui", "v1")
            ):
                slug = segs[0]
        elif any(h in host for h in _ATS_SUBDOMAIN_SLUG_HOSTS):
            prefix = host.split(".")[0]
            if prefix and prefix not in ("www", "wd1", "wd2", "wd3", "wd5", "apply", "jobs", "careers", "my"):
                slug = prefix
            elif "myworkdayjobs" in host and len(host.split(".")) > 3:
                slug = host.split(".")[0]
        if slug:
            slug_n = normalize_company(slug)
            if slug_n:
                ids.add(f"name:{slug_n}")

        ats_host = any(h in host for h in _ATS_HOSTS) or any(h in host for h in _ATS_EXTRA_HOSTS)
        is_portal_host = any(h in host for h in _PORTAL_HOSTS) or _root_domain(host).startswith(_PORTAL_HOST_PREFIXES)
        if not ats_host and not is_portal_host:
            ids.add(f"dom:{_root_domain(host)}")
        if dom and dom != host and not (any(h in dom for h in _ATS_HOSTS) or any(h in dom for h in _ATS_EXTRA_HOSTS) or any(h in dom for h in _PORTAL_HOSTS) or _root_domain(dom).startswith(_PORTAL_HOST_PREFIXES)):
            ids.add(f"dom:{_root_domain(dom)}")
    return ids


def requisition_tokens(url: str) -> set[str]:
    """Identifiers embedded in an application URL (ATS requisition ids, UUIDs)."""
    raw = (url or "").strip()
    if not raw:
        return set()
    tokens: set[str] = set()
    try:
        parts = urlparse(raw if "://" in raw else "https://" + raw)
    except Exception:
        return tokens
    host = (parts.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (parts.path or "").lower()
    ats_host = any(h in host for h in _ATS_HOSTS)
    for k, v in parse_qsl(parts.query or "", keep_blank_values=False):
        kl = k.lower()
        val = v.strip().lower()
        if kl in _REQ_PARAMS and len(val) >= 3:
            tokens.add(f"req:{val}")
            if val.isdigit():
                tokens.add(f"num:{val}")
        if _UUID_RE.fullmatch(val):
            tokens.add(f"uuid:{val}")
    for m in _UUID_RE.finditer(path):
        tokens.add(f"uuid:{m.group(0)}")
    for m in _NUMERIC_JOB_PATH_RE.finditer(path):
        tokens.add(f"job:{host}:{m.group(1)}")
        if ats_host:
            tokens.add(f"num:{m.group(1)}")
    return tokens


def _counts_as_applied(row: dict[str, str]) -> bool:
    status = (row.get("status") or "").strip().lower()
    reason = (row.get("reason") or "").strip().lower()
    if status in {"submitted", "submission_unknown", "needs_review"}:
        return True
    if status == "skipped" and reason in ("already_applied", "already applied"):
        return True  # the portal/employer says this profile already applied there
    return reason in _AMBIGUOUS_REASONS or "no_confirmation" in reason or "unknown_result" in reason


def _counts_as_attempted(row: dict[str, str]) -> bool:
    """True when the employer application page/form was actually opened for this row.

    One company = one attempt (user rule, 2026-12-18): a company is burned the first time
    we open its application (e.g. Stripe ``form_not_ready`` repeated 236 times). Applied
    rows always count. A ``failed`` row counts unless the browser/tab died before the page
    could be worked (infrastructure faults do not burn a company). A ``skipped`` row counts
    when the form was reached (unanswered question, validation, no submit button, modal
    incomplete, captcha, cover-letter-only, already applied…) but not for discovery-level
    skips (company/requisition already used, offsite unavailable, no portal apply control).
    """
    if _counts_as_applied(row):
        return True
    status = (row.get("status") or "").strip().lower()
    reason = (row.get("reason") or "").strip()
    low = reason.lower()
    if status == "skipped":
        head = low.split(":", 1)[0].strip()
        if low in _NON_ATTEMPT_SKIPS or head in _NON_ATTEMPT_SKIPS:
            return False
        return True
    if status == "failed":
        if any(marker in low for marker in _INFRA_FAILURE_MARKERS):
            return False
        return True
    return False


def _applied_index(csv_path: str | Path = "applications.csv") -> dict[str, Any]:
    """Applied rows + O(1) lookup indices (cached by mtime/size)."""
    path = Path(csv_path)
    key = str(path.resolve()) if path.exists() else str(path)
    empty: dict[str, Any] = {
        "rows": [],
        "by_platform_job": {},
        "by_url": {},
        "by_token": {},
        "by_company_title": {},
        "by_company_id": {},
        "by_company_attempted": {},
    }
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return empty
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] == stamp[0] and cached[1] == stamp[1]:
            return cached[2]

    rows: list[dict[str, Any]] = []
    by_platform_job: dict[tuple[str, str], dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    by_token: dict[str, dict[str, Any]] = {}
    by_company_title: dict[tuple[str, str], dict[str, Any]] = {}
    by_company_id: dict[str, dict[str, Any]] = {}
    by_company_attempted: dict[str, dict[str, Any]] = {}

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            for raw in csv.DictReader(handle):
                is_applied = _counts_as_applied(raw)
                is_attempted = _counts_as_attempted(raw)
                if not (is_applied or is_attempted):
                    continue
                url = raw.get("url") or ""
                plat = (raw.get("platform") or "").strip().lower()
                jid = (raw.get("job_id") or "").strip()
                title_n = normalize_title(raw.get("title") or "")
                comp_n = normalize_company(raw.get("company") or "")
                url_c = canonical_url(url)
                toks = requisition_tokens(url)
                comp_ids = company_identifiers(raw.get("company") or "", url)
                entry = {
                    "platform": plat,
                    "job_id": jid,
                    "title": title_n,
                    "company": comp_n,
                    "url": url_c,
                    "tokens": toks,
                    "company_ids": comp_ids,
                    "status": (raw.get("status") or "").strip().lower(),
                    "reason": (raw.get("reason") or "").strip(),
                }
                for cid in comp_ids:
                    if cid not in by_company_attempted:
                        by_company_attempted[cid] = entry
                if not is_applied:
                    continue
                rows.append(entry)
                if plat and jid and (plat, jid) not in by_platform_job:
                    by_platform_job[(plat, jid)] = entry
                if url_c and url_c not in by_url:
                    by_url[url_c] = entry
                for tok in toks:
                    if tok not in by_token:
                        by_token[tok] = entry
                if comp_n and title_n and (comp_n, title_n) not in by_company_title:
                    by_company_title[(comp_n, title_n)] = entry
                for cid in comp_ids:
                    if cid not in by_company_id:
                        by_company_id[cid] = entry
    except OSError:
        return empty

    index = {
        "rows": rows,
        "by_platform_job": by_platform_job,
        "by_url": by_url,
        "by_token": by_token,
        "by_company_title": by_company_title,
        "by_company_id": by_company_id,
        "by_company_attempted": by_company_attempted,
    }
    with _CACHE_LOCK:
        _CACHE[key] = (stamp[0], stamp[1], index)
    return index


def _applied_rows(csv_path: str | Path = "applications.csv") -> list[dict]:
    """Applied rows with their normalised requisition identity (cached by mtime/size)."""
    return list(_applied_index(csv_path)["rows"])


def clear_company_cache() -> None:
    """Drop the memoised index (tests)."""
    with _CACHE_LOCK:
        _CACHE.clear()


# --------------------------------------------------------------------- requisition checks


def find_requisition_match(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
    platform: str = "",
) -> dict | None:
    """Return the applied ledger row for the same requisition, or None."""
    platform_n = (platform or "").strip().lower()
    job_id_s = str(job_id or "").strip()
    url_c = canonical_url(url)
    tokens = requisition_tokens(url)
    company_n = normalize_company(company)
    title_n = normalize_title(title)
    if not (job_id_s or url_c or title_n):
        return None
    idx = _applied_index(csv_path)
    if platform_n and job_id_s:
        hit = idx["by_platform_job"].get((platform_n, job_id_s))
        if hit is not None:
            return hit
    if url_c:
        hit = idx["by_url"].get(url_c)
        if hit is not None:
            return hit
    if tokens:
        by_token = idx["by_token"]
        for tok in tokens:
            hit = by_token.get(tok)
            if hit is not None:
                return hit
    if company_n and title_n:
        hit = idx["by_company_title"].get((company_n, title_n))
        if hit is not None:
            return hit
    return None


def is_requisition_applied(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
    platform: str = "",
) -> bool:
    return find_requisition_match(company, csv_path, title=title, url=url, job_id=job_id, platform=platform) is not None


def applied_companies(csv_path: str | Path = "applications.csv") -> set[str]:
    """Companies that have at least one applied row (reporting only — never blocks)."""
    return {row["company"] for row in _applied_rows(csv_path) if row["company"]}


def find_company_match(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    url: str = "",
    company_domain: str = "",
) -> dict | None:
    """Return the applied ledger row for the same company (name, domain or ATS slug)."""
    ids = company_identifiers(company, url, company_domain)
    if not ids:
        return None
    idx = _applied_index(csv_path)
    by_company_id = idx["by_company_id"]
    for cid in ids:
        hit = by_company_id.get(cid)
        if hit is not None:
            return hit
    return None


def is_company_applied(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    url: str = "",
    company_domain: str = "",
) -> bool:
    """Mandatory gate: True when this company already has an application in the ledger."""
    return find_company_match(company, csv_path, url=url, company_domain=company_domain) is not None


def find_attempted_match(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    url: str = "",
    company_domain: str = "",
) -> dict | None:
    """Return the ledger row for an earlier form attempt at this company (informational).

    Diagnostic/reporting only since the 2026-12-23 attempted-retry approval: the
    returned row reflects an attempt without submission evidence and does not block.
    """
    ids = company_identifiers(company, url, company_domain)
    if not ids:
        return None
    idx = _applied_index(csv_path)
    by_attempted = idx["by_company_attempted"]
    for cid in ids:
        hit = by_attempted.get(cid)
        if hit is not None:
            return hit
    return None


def is_company_attempted(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    url: str = "",
    company_domain: str = "",
) -> bool:
    """True when this company has an earlier form attempt row (diagnostic only)."""
    return find_attempted_match(company, csv_path, url=url, company_domain=company_domain) is not None


def guard_reason(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
    platform: str = "",
    company_domain: str = "",
) -> str:
    """Return the permanent block reason, or '' when this application may proceed.

    Order: submission evidence at the company (name, domain or ATS slug) →
    ``company_already_applied``; then requisition checks → ``requisition_already_applied``.
    Earlier attempts without submission evidence are retry-eligible (approved 2026-12-23).
    """
    if os.environ.get("MK_JOB_LEVEL_DEDUP") != "1":
        if is_company_applied(company, csv_path, url=url, company_domain=company_domain):
            return BLOCK_REASON
    if (title or url or job_id) and is_requisition_applied(
        company, csv_path, title=title, url=url, job_id=job_id, platform=platform
    ):
        return REQUISITION_REASON
    return ""


# --------------------------------------------------------------------------- claims


def _claim_dir(csv_path: str | Path) -> Path:
    return Path(csv_path).parent / "logs" / "company_claims"


def _claim_key(company: str, *, title: str = "", url: str = "", job_id: str = "") -> str:
    """One claim per company by default, or per requisition when MK_JOB_LEVEL_DEDUP=1."""
    norm = normalize_company(company)
    if os.environ.get("MK_JOB_LEVEL_DEDUP") == "1" and (job_id or url or title):
        import hashlib

        ident = f"{norm}|{job_id}|{canonicalize_job_url(url) if url else ''}|{normalize_title(title)}"
        digest = hashlib.sha1(ident.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
        return f"{norm or 'unknown'}__{digest}"
    if norm:
        return norm
    if url:
        ids = [i for i in company_identifiers("", url) if i.startswith("name:")]
        if ids:
            return ids[0].split(":", 1)[1]
    return "unknown"


def _claim_path(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
) -> Path | None:
    norm = normalize_company(company)
    if not norm:
        return None
    return _claim_dir(csv_path) / f"{_claim_key(company, title=title, url=url, job_id=job_id)}.json"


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
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
) -> bool:
    """Atomically claim one requisition for an application attempt (cross-process).

    Returns True when this process holds the claim (re-entrant within the same pid).
    A claim whose owner pid is dead or that is older than ``ttl_seconds`` is reclaimed.
    """
    path = _claim_path(company, csv_path, title=title, url=url, job_id=job_id)
    if path is None:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    payload_bytes = json.dumps(
        {
            "pid": os.getpid(),
            "owner": owner,
            "ts": time.time(),
            "company": normalize_company(company),
            "title": normalize_title(title),
            "url": canonical_url(url),
            "job_id": str(job_id or "").strip(),
        }
    ).encode()
    for _attempt in range(2):
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            tmp_path.write_bytes(payload_bytes)
            try:
                os.link(tmp_path, path)
                return True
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
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return False


def release_company(
    company: str,
    csv_path: str | Path = "applications.csv",
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
) -> None:
    """Release a claim held by this process (after a non-submitted outcome).

    Matches by exact key first; falls back to scanning this company's claim files owned
    by this pid, so a claim taken with a slightly different identity string (e.g. the
    driver hashed the job id, the runner hashed the URL) is still released.
    """
    norm = normalize_company(company)
    if not norm:
        return
    exact = _claim_path(company, csv_path, title=title, url=url, job_id=job_id)
    candidates: list[Path] = []
    if exact is not None:
        candidates.append(exact)
    directory = _claim_dir(csv_path)
    if directory.exists():
        for p in directory.glob(f"{norm}*.json"):
            stem = p.stem
            if stem == norm or stem.startswith(norm + "__"):
                if p not in candidates:
                    candidates.append(p)
    want_title = normalize_title(title)
    want_url = canonical_url(url)
    want_job = str(job_id or "").strip()
    for path in candidates:
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if info.get("pid") != os.getpid():
            continue
        if want_title or want_url or want_job:
            same = (
                (want_title and info.get("title") == want_title)
                or (want_url and info.get("url") == want_url)
                or (want_job and str(info.get("job_id") or "") == want_job)
            )
            if not same:
                continue
        try:
            path.unlink()
        except OSError:
            pass


def claim_for_application(
    company: str,
    csv_path: str | Path = "applications.csv",
    owner: str = "",
    *,
    title: str = "",
    url: str = "",
    job_id: str = "",
    platform: str = "",
) -> str:
    """Full guard: '' when this runner may apply, else the skip reason.

    Returns ``requisition_already_applied`` (ledger already has this requisition),
    ``requisition_in_progress`` (another live runner holds the claim), or '' when the
    claim was acquired (the caller must ``release_company`` with the same identity if
    the attempt does not submit).
    """
    reason = guard_reason(company, csv_path, title=title, url=url, job_id=job_id, platform=platform)
    if reason:
        return reason
    if not claim_company(company, csv_path=csv_path, owner=owner, title=title, url=url, job_id=job_id):
        return IN_PROGRESS_REASON
    return ""
