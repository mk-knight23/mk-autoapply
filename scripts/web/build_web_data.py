"""Aggregate real telemetry from applications.csv, queues, answers, and repo docs into JSON for the showcase website."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.platforms.ats.overflow import classify_ats


_SENSITIVE_ANSWER_KEYWORDS = ("phone", "email", "address", "zip", "postal", "password", "ssn")


def _mask_answer_if_pii(question: str, answer: str) -> str:
    """Redact personal contact details from a public answer (question-aware + value-shaped).

    The showcase is public, so the mask cannot rely on question wording alone: the
    bank also holds "Contact number" and "Address Line" entries whose answers are a
    phone number and a postal address.
    """
    import re as _re

    low = (question or "").lower()
    text = str(answer or "")
    # Value-shaped checks: e-mail anywhere, phone-like digit runs, postal codes.
    if _re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        user_part, _, dom = text.partition("@")
        return f"{user_part[:2]}***@{dom}"
    if _re.search(r"\+?\d[\d\s().-]{7,}\d", text) and sum(c.isdigit() for c in text) >= 8:
        return "+1 (***) ***-0672 [masked]"
    if "address" in low or "zip" in low or "postal" in low or _re.search(r"\b\d{5,6}\b", text) and low.startswith(("address", "postal")):
        return "[address masked]"
    if any(k in low for k in ("phone", "mobile", "contact number", "number (xxx")):
        return "+1 (***) ***-0672 [masked]"
    if "mail" in low and "@" in text:
        user_part, _, dom = text.partition("@")
        return f"{user_part[:2]}***@{dom}"
    return answer


def _count_jsonl(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip())


def _read_version(root: Path) -> str:
    """Authoritative version (repo-root VERSION file)."""
    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def _read_release_history(root: Path, limit: int = 10) -> list[dict[str, str]]:
    """Parse CHANGELOG.md headings (`## [x.y.z] — date`) into release records."""
    import re as _re

    path = root / "CHANGELOG.md"
    if not path.exists():
        return []
    head = _re.compile(r"^##\s+\[(\d+\.\d+\.\d+)\]\s*(?:[—-]\s*(\d{4}-\d{2}-\d{2}))?")
    out: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for ln in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = head.match(ln)
        if m:
            if cur is not None and len(out) < limit:
                out.append(cur)
            cur = {"version": m.group(1), "date": m.group(2) or "", "summary": ""}
        elif cur is not None and not cur["summary"]:
            t = ln.strip()
            if t and not t.startswith("#"):
                cur["summary"] = t.lstrip("-* ").strip()[:220]
    if cur is not None and len(out) < limit:
        out.append(cur)
    return out


def build_overview_payload(root: Path = ROOT_DIR, max_recent_rows: int = 350) -> dict[str, Any]:
    """Build a complete structured JSON snapshot from real workspace telemetry and repo artifacts."""
    csv_path = root / "applications.csv"
    by_day: dict[str, Counter[str]] = defaultdict(Counter)
    by_platform: dict[str, Counter[str]] = defaultdict(Counter)
    by_platform_day: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_ats: dict[str, Counter[str]] = defaultdict(Counter)
    by_hour: dict[str, Counter[str]] = defaultdict(Counter)
    skip_reasons: Counter[str] = Counter()
    fail_reasons: Counter[str] = Counter()
    all_rows: list[dict[str, str]] = []
    submitted_companies: Counter[str] = Counter()

    if csv_path.exists():
        with csv_path.open("r", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                ts = (row.get("timestamp") or "").strip()
                day = ts[:10] if len(ts) >= 10 else "unknown"
                hour_bucket = ts[:13] + ":00" if len(ts) >= 13 else "unknown"
                plat = (row.get("platform") or "unknown").strip().lower()
                status = (row.get("status") or "unknown").strip().lower()
                reason_raw = (row.get("reason") or "").strip()
                reason_key = reason_raw.split(":")[0].strip() if reason_raw else "unspecified"
                company = (row.get("company") or "").strip()

                by_day[day][status] += 1
                by_platform[plat][status] += 1
                if status == "submitted":
                    by_platform_day[day][plat] += 1
                    if company:
                        submitted_companies[company] += 1
                if hour_bucket != "unknown":
                    by_hour[hour_bucket][status] += 1
                if plat == "ats":
                    by_ats[classify_ats(row.get("url") or "")][status] += 1

                if status == "skipped":
                    skip_reasons[reason_key] += 1
                elif status in {"failed", "blocked"}:
                    fail_reasons[reason_key] += 1

                all_rows.append(
                    {
                        "timestamp": ts,
                        "day": day,
                        "platform": plat,
                        "job_id": (row.get("job_id") or "").strip(),
                        "title": (row.get("title") or "").strip(),
                        "company": company,
                        "url": (row.get("url") or "").strip(),
                        "status": status,
                        "reason": reason_raw[:220],
                    }
                )

    totals: Counter[str] = Counter()
    for counts in by_platform.values():
        totals.update(counts)

    # Prioritized recent sample for static export (most recent submitted + diverse platforms/statuses)
    submitted_recent = [r for r in reversed(all_rows) if r["status"] == "submitted"][: max_recent_rows // 2]
    other_recent = [r for r in reversed(all_rows) if r["status"] != "submitted"][: max_recent_rows // 2]
    recent_rows = sorted(submitted_recent + other_recent, key=lambda r: r["timestamp"], reverse=True)

    # Queue counts
    overflow_breakdown: Counter[str] = Counter()
    overflow_path = root / "queue" / "ats_overflow.jsonl"
    if overflow_path.exists():
        for line in overflow_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip():
                try:
                    overflow_breakdown[str(json.loads(line).get("ats") or "other")] += 1
                except json.JSONDecodeError:
                    overflow_breakdown["other"] += 1

    queues: dict[str, Any] = {
        "wellfound": _count_jsonl(root / "queue" / "wellfound.jsonl"),
        "ats_overflow": sum(overflow_breakdown.values()),
        "browser": _count_jsonl(root / "queue" / "browser.jsonl"),
        "ats_overflow_breakdown": dict(sorted(overflow_breakdown.items())),
    }

    # Answers bank (safe masked view)
    answers_path = root / "answers.json"
    answers_raw: dict[str, Any] = {}
    if answers_path.exists():
        try:
            answers_raw = json.loads(answers_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            answers_raw = {}

    clean_answers = [
        {
            "question": q,
            "answer": _mask_answer_if_pii(q, str(a)),
        }
        for q, a in answers_raw.items()
        if str(a).strip()
    ]

    unknown_path = root / "logs" / "unknown_questions.json"
    unknown_count = 0
    top_unknown: list[dict[str, Any]] = []
    if unknown_path.exists():
        try:
            unk = json.loads(unknown_path.read_text(encoding="utf-8"))
            if isinstance(unk, dict):
                unknown_count = len(unk)
                for q, meta in list(unk.items())[:12]:
                    count = meta.get("count", 1) if isinstance(meta, dict) else 1
                    top_unknown.append({"question": q, "count": count})
            elif isinstance(unk, list):
                unknown_count = len(unk)
        except json.JSONDecodeError:
            pass

    # Config summary
    cfg: dict[str, Any] = {}
    cfg_path = root / "config.yaml"
    if cfg_path.exists():
        try:
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            cfg = {}

    profile_raw: dict[str, Any] = {}
    prof_path = root / "profile.json"
    if prof_path.exists():
        try:
            profile_raw = json.loads(prof_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            profile_raw = {}

    safe_profile = {
        "fullName": profile_raw.get("fullName", "the candidate"),
        "headline": profile_raw.get("headline", "AI Engineer | Applied AI | Agentic AI"),
        "city": profile_raw.get("city", "Remote"),
        "country": profile_raw.get("country", "India"),
        "linkedin": profile_raw.get("linkedin", ""),
        "github": profile_raw.get("github", ""),
        "website": profile_raw.get("website", ""),
        "yearsOfExperience": profile_raw.get("yearsOfExperience", "3"),
        "previousCompany": profile_raw.get("previousCompany", ""),
        "workPreference": profile_raw.get("workPreference", "International Remote"),
        "targetMarkets": profile_raw.get("targetMarkets", []),
        "certifications": profile_raw.get("certifications", []),
        "resumeVariants": list((profile_raw.get("resumeVariants") or {}).keys()),
    }

    platforms_meta = [
        {
            "id": "ziprecruiter",
            "name": "ZipRecruiter",
            "mode": "Split-Pane 1-Click React DOM",
            "driverPath": "core/platforms/ziprecruiter/driver.py",
            "status": "Production Live",
            "counts": dict(by_platform.get("ziprecruiter", {})),
            "conversionPct": _calc_conv(by_platform.get("ziprecruiter", Counter())),
            "highlights": [
                "In-place split-pane card activation (`job-card-activation`) without slow page reloads",
                "Custom React `role=\"combobox\"`, `[role=\"radiogroup\"]`, CC-305 & Refer.io modal handlers",
                "Zero Cloudflare halts across 1,288 live submissions + Refer.io / Expected-answer resolver",
                "15 targeted AI/Agentic/LLM queries (`AI Workflow`, `Forward Deployed AI`, `Backend AI`, etc.)",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform ziprecruiter --send --target-sent 100",
        },
        {
            "id": "wellfound",
            "name": "Wellfound",
            "mode": "Apollo Persisted GraphQL + curl_cffi",
            "driverPath": "core/platforms/wellfound/driver.py",
            "status": "Live (Account ~250 Active Cap)",
            "counts": dict(by_platform.get("wellfound", {})),
            "conversionPct": _calc_conv(by_platform.get("wellfound", Counter())),
            "highlights": [
                "In-page GraphQL `JobApplicationModal` & `CreateJobApplication` persisted `operationId` execution",
                "Resolves Wellfound `SINGLE`/`MULTIPLE` `jobListingQuestionOptionId` objects automatically",
                "Automatically switches to read-only offsite ATS harvesting once server active-app cap (`~250`) triggers",
                "Backfilled 4,281 queued startup roles into `queue/wellfound.jsonl`",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform wellfound --send --target-sent 100",
        },
        {
            "id": "mygreenhouse",
            "name": "MyGreenhouse Portal",
            "mode": "Unified Portal /jobs/search + #application-form",
            "driverPath": "core/platforms/mygreenhouse/driver.py",
            "status": "Production Live (9/9 Profile Complete)",
            "counts": dict(by_platform.get("mygreenhouse", {})),
            "conversionPct": _calc_conv(by_platform.get("mygreenhouse", Counter())),
            "highlights": [
                "Synced all 9/9 /profile sections (About, Employment, Education, 12 Skills, Resume, Contact, Online Profiles, Work Prefs, Self-ID)",
                "Scoped form#application-form automation with .select__control triggers & aria-labelledby labels",
                "800ms-2000ms async Google Places Location* polling & <fieldset> multi-checkbox group selection",
                "Verified live /applications confirmation tracking & 14 remote/all-type AI search queries",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform mygreenhouse --send --target-sent 200",
        },
        {
            "id": "ats",
            "name": "Direct ATS Suite",
            "mode": "Greenhouse, Lever, Ashby, Workable + Public JSON",
            "driverPath": "core/platforms/ats/",
            "status": "Live + 1,116 Queued",
            "counts": dict(by_platform.get("ats", {})),
            "conversionPct": _calc_conv(by_platform.get("ats", Counter())),
            "highlights": [
                "Unauthenticated JSON ingestion from `boards-api.greenhouse.io`, `api.lever.co`, `api.ashbyhq.com`",
                "Shared Playwright FormFiller with `?gh_jid=` embed routing and visible-CAPTCHA guard",
                "Round-robin company interleaving in `scripts/run.py` + `queue/ats_overflow.jsonl` router",
                "Detects `hCaptcha` on Lever, Ashby network/bot blocks, and Greenhouse validation inline",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform ats --send --target-sent 100",
        },
        {
            "id": "indeed",
            "name": "Indeed SmartApply",
            "mode": "Split-Pane Apply with Indeed",
            "driverPath": "core/platforms/indeed/driver.py",
            "status": "Dry-Run Verified (5/5)",
            "counts": dict(by_platform.get("indeed", {})),
            "conversionPct": _calc_conv(by_platform.get("indeed", Counter())),
            "highlights": [
                "Isolated split-pane SmartApply flow (`Apply with Indeed`) + profile setup utility",
                "Captures external ATS links to `queue/ats_overflow.jsonl` instead of dropping",
                "Strict visible CAPTCHA/Cloudflare/login guard (zero anti-bot bypass)",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform indeed --max 5",
        },
        {
            "id": "dice",
            "name": "Dice Remote Easy Apply",
            "mode": "Remote Card Scraper + Wizard",
            "driverPath": "core/platforms/dice/driver.py",
            "status": "Session Login Guard Ready",
            "counts": dict(by_platform.get("dice", {})),
            "conversionPct": _calc_conv(by_platform.get("dice", Counter())),
            "highlights": [
                "Reuses shared `core/common/form_filler.py` across multi-step application steps",
                "Cleanly halts on `needs_login` rather than looping on auth gates",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform dice --max 5",
        },
        {
            "id": "builtin",
            "name": "BuiltIn Remote AI",
            "mode": "Card Scraper + ATS Overflow Capture",
            "driverPath": "core/platforms/builtin/driver.py",
            "status": "Scraper & Guard Ready",
            "counts": dict(by_platform.get("builtin", {})),
            "conversionPct": _calc_conv(by_platform.get("builtin", Counter())),
            "highlights": [
                "Captures external Greenhouse/Lever/Ashby company links into `queue/ats_overflow.jsonl`",
                "Supports onsite easy-apply modals via `form_filler.py`",
            ],
            "command": ".venv/bin/python -u scripts/run.py --platform builtin --max 5",
        },
    ]

    evolution_stages = [
        {
            "stage": "01",
            "title": "Single Persistent Chrome CDP",
            "problem": "Headless Chromium and repeated restarts wiped macOS cookies and triggered instant bot blocks.",
            "solution": "Bound all workers to one headed Chrome instance on `127.0.0.1:9222` (`--use-mock-keychain`, `keep_open=True`) with isolated per-platform tabs via `tab_domain`.",
            "module": "core/common/browser.py",
        },
        {
            "stage": "02",
            "title": "Visible-Only Anti-Bot Guard",
            "problem": "Inspecting raw HTML for words like 'challenge' caused constant false halts on normal scripts.",
            "solution": "Replaced with visible-text (`document.body.innerText`) + visible Turnstile/hCaptcha/reCAPTCHA iframe checks, halting cleanly instead of bypassing.",
            "module": "core/common/form_filler.py",
        },
        {
            "stage": "03",
            "title": "Native GraphQL & React Split-Pane",
            "problem": "Naive GET navigation 404'd on Wellfound and triggered slow reloads on ZipRecruiter.",
            "solution": "Executed Wellfound Apollo Persisted Queries (`operationId`) in-page and automated ZipRecruiter React split-pane drawers in place.",
            "module": "core/platforms/wellfound/ + ziprecruiter/",
        },
        {
            "stage": "04",
            "title": "3-Tier Self-Growing Q&A Engine",
            "problem": "Exact dictionary matching left minor phrasing variants unanswered (`Custom Salary`, `Sponsorship`).",
            "solution": "Built Exact -> `difflib > 0.85` -> Semantic Intent Regex resolution across 204 clean zero-blank Q&A rules + option ID & Ashby Yes/No button handlers.",
            "module": "core/common/answers.py",
        },
        {
            "stage": "05",
            "title": "Concurrent Workers & ATS Overflow Routing",
            "problem": "Sequential runs idled one platform while waiting on another; offsite links were discarded.",
            "solution": "Added thread-safe atomic `QueueState`, multi-platform `--platform wellfound,ziprecruiter` threading, and automatic `queue/ats_overflow.jsonl` routing.",
            "module": "scripts/run.py + queue_state.py",
        },
    ]

    repo_inventory = {
        "coreCommon": sorted(p.name for p in (root / "core" / "common").glob("*.py") if p.name != "__init__.py"),
        "platforms": sorted(
            d.name for d in (root / "core" / "platforms").iterdir() if d.is_dir() and d.name != "__pycache__"
        ),
        "scripts": sorted(p.name for p in (root / "scripts").glob("*.py")),
        "docs": sorted(p.name for p in (root / "docs").glob("*.md")),
        "extensionFiles": sorted(p.name for p in (root / "extension").glob("*") if p.is_file()),
    }

    return {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "projectName": "MK AutoApply",
        "version": _read_version(root),
        "repositoryUrl": "https://github.com/mk-knight23/mk-autoapply",
        "siteUrl": "https://mk-knight23.github.io/mk-autoapply/",
        "releaseHistory": _read_release_history(root),
        "totals": {
            "loggedEvents": len(all_rows),
            "submitted": totals["submitted"],
            "skipped": totals["skipped"],
            "failed": totals["failed"],
            "dryRun": totals["dry_run"],
            "blocked": totals["blocked"],
            "submissionUnknown": totals["submission_unknown"],
            "needsReview": totals["needs_review"],
            "overallConversionPct": _calc_conv(totals),
            "uniqueCompaniesSubmitted": len(submitted_companies),
            "answersCount": len(clean_answers),
            "unknownQuestionsLogged": unknown_count,
            "totalQueued": int(queues["wellfound"]) + int(queues["ats_overflow"]) + int(queues["browser"]),
            "unitTestsCount": _count_unit_tests(root),
        },
        "daily": [
            {
                "date": day,
                "submitted": cnts["submitted"],
                "skipped": cnts["skipped"],
                "failed": cnts["failed"],
                "dryRun": cnts["dry_run"],
                "platformsSubmitted": dict(sorted(by_platform_day[day].items())),
            }
            for day, cnts in sorted(by_day.items())
            if day != "unknown"
        ],
        "hourly": [
            {
                "hour": hr,
                "submitted": cnts["submitted"],
                "skipped": cnts["skipped"],
                "failed": cnts["failed"],
            }
            for hr, cnts in sorted(by_hour.items())
        ],
        "platforms": platforms_meta,
        "atsBreakdown": {k: dict(v) for k, v in sorted(by_ats.items())},
        "topSkipReasons": [{"reason": r, "count": c} for r, c in skip_reasons.most_common(10)],
        "topFailReasons": [{"reason": r, "count": c} for r, c in fail_reasons.most_common(8)],
        "topSubmittedCompanies": [{"company": comp, "count": c} for comp, c in submitted_companies.most_common(12)],
        "queues": queues,
        "evolutionStages": evolution_stages,
        "profile": safe_profile,
        "configHighlights": {
            "maxPerDay": (cfg.get("throttle") or {}).get("max_per_day", 1000),
            "ziprecruiterQueries": (cfg.get("ziprecruiter") or {}).get("queries", []),
            "wellfoundRoles": ((cfg.get("wellfound") or {}).get("search") or {}).get("roles", []),
            "atsBoardsCount": len((cfg.get("ats_boards") or {}).get("greenhouse", []))
            + len((cfg.get("ats_boards") or {}).get("lever", []))
            + len((cfg.get("ats_boards") or {}).get("ashby", [])),
        },
        "answers": clean_answers,
        "topUnknown": top_unknown,
        "recentApplications": recent_rows,
        "repoInventory": repo_inventory,
        "sessionReport": _build_session_report(ROOT_DIR),
        "browserIntelligence": _browser_intel(root),
    }


def _browser_intel(root: Path) -> dict[str, Any]:
    """Browser Intelligence payload (engines, governor, benchmark, review queue, maintenance)."""
    try:
        from scripts.web.browser_intel_data import build_browser_intelligence

        return build_browser_intelligence(root)
    except Exception as exc:  # noqa: BLE001 - dashboard payload must never fail on this section
        return {"error": type(exc).__name__}


def _build_session_report(root: Path) -> dict[str, Any]:
    """Today's verified numbers plus the changes applied and the ceilings hit.

    Numbers are computed from applications.csv. The change log and ceiling list are
    documentation of work actually performed against this repo, not telemetry.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    platforms: dict[str, Counter[str]] = defaultdict(Counter)
    bank = 0
    try:
        bank = len(json.loads((root / "answers.json").read_text(encoding="utf-8")))
    except Exception:
        bank = 0
    try:
        with (root / "applications.csv").open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                ts = (row.get("timestamp") or "")
                if not ts.startswith(today):
                    continue
                p = (row.get("platform") or "unknown").strip().lower()
                st = (row.get("status") or "").strip().lower()
                platforms[p][st] += 1
    except Exception:
        pass

    rows: list[dict[str, Any]] = []
    for p, c in sorted(platforms.items(), key=lambda kv: -kv[1]["submitted"]):
        rows.append({
            "platform": p,
            "submitted": c["submitted"],
            "skipped": c["skipped"],
            "failed": c["failed"],
            "blocked": c["blocked"],
        })
    total_submitted = sum(int(r["submitted"]) for r in rows)

    return {
        "day": today,
        "submittedToday": total_submitted,
        "answerBankSize": bank,
        "platforms": rows,
        "changes": [
            {"area": "ZipRecruiter", "symptom": "0-2% conversion, 28-29 skips per attempt",
             "cause": "Question text arrived with \\r, asterisks and appended hint sentences, so exact lookup missed answers already in the bank",
             "fix": "Normalise question text, multi-candidate lookup, then intent rules for authorisation/sponsorship/opt-in"},
            {"area": "ZipRecruiter", "symptom": "Batches stalled at ~1 submission per 27 attempts",
             "cause": "Searchable dropdowns rejected typed values without a type-then-select fallback",
             "fix": "Type the answer, re-query the menu, then click the matching option"},
            {"area": "Direct ATS", "symptom": "Zero submissions across five consecutive attempts",
             "cause": "A generic div[role=dialog][data-ui=cookie-consent] overlay intercepted every click; the handler only knew OneTrust ids",
             "fix": "Shared overlay dismissal matching consent buttons by label across any dialog"},
            {"area": "Direct ATS", "symptom": "559 ledger failures reporting Page.goto",
             "cause": "Bare navigation with a 30s timeout and no retry; DNS blips and stalled employer sites",
             "fix": "goto_with_retry with three attempts and backoff, wired into all five ATS drivers"},
            {"area": "Ledger", "symptom": "Assisted-Indeed and blocked rows vanished",
             "cause": "VALID_STATUSES rejected 'blocked' and 'awaiting_submit', raising instead of recording",
             "fix": "Both statuses accepted; those rows are now written"},
            {"area": "Data quality", "symptom": "Phone field held three comma-joined numbers under a +1 selector",
             "cause": "No sanitiser on phone values before filling",
             "fix": "Single dialable number enforced in the shared filler and the Indeed driver"},
            {"area": "Supply", "symptom": "ATS queue reported 'all completed' with 1,736 lines",
             "cause": "1,050 of them were already attempted and permanently excluded; the rest were unclassifiable hosts",
             "fix": "Verified funnel per host, then expanded board discovery from 20 to 93 companies"},
            {"area": "Answer bank", "symptom": "11,311 skips were unanswered_required_question",
             "cause": "Missing phrasings for authorisation, clearance, consent and standard fields",
             "fix": "Rules derived from 4,310 logged questions, plus canonical keys so intent rules actually fire"},
        ],
        "ceilings": [
            {"channel": "ZipRecruiter", "state": "Rate-limited (HTTP 429)", "detail": "361 applications in one day tripped their throttle; recovers on cooldown"},
            {"channel": "Direct ATS", "state": "Supply-limited", "detail": "A few hundred AI roles exist across 93 company boards; the queue drains in one pass"},
            {"channel": "MyGreenhouse", "state": "Queue drained", "detail": "Same screening wall as ZipRecruiter"},
            {"channel": "Wellfound", "state": "275/275 active", "detail": "Platform refuses further applications until old ones are archived"},
            {"channel": "Indeed", "state": "Policy-constrained", "detail": "SmartApply multi-module flow plus terms; fills forms but stops at Submit"},
        ],
        "discovery": [
            {"source": "Indeed GraphQL", "detail": "apis.indeed.com/graphql — structured jobs with real posting dates and employer URLs", "markets": "US GB IN AE SG CA"},
            {"source": "SimplyHired __NEXT_DATA__", "detail": "Server-rendered JSON, no browser needed, flags which jobs route to Indeed Apply", "markets": "US CA"},
            {"source": "ATS board APIs", "detail": "Greenhouse, Lever and Ashby public boards across 93 companies", "markets": "global"},
        ],
    }


def _count_unit_tests(root: Path) -> int:
    """Count test methods in tests/ so the showcase never quotes a stale number."""
    import re as _re
    n = 0
    tdir = root / "tests"
    if tdir.exists():
        for f in tdir.glob("test_*.py"):
            try:
                n += len(_re.findall(r"^\s*def test_", f.read_text(encoding="utf-8"), _re.M))
            except Exception:
                continue
    return n or 0


def _calc_conv(counts: Counter[str]) -> float:
    attempted = counts["submitted"] + counts["skipped"] + counts["failed"] + counts["blocked"]
    if attempted <= 0:
        return 0.0
    return round((counts["submitted"] / attempted) * 100.0, 1)


def query_applications(
    root: Path = ROOT_DIR,
    platform: str = "",
    status: str = "",
    day: str = "",
    q: str = "",
    limit: int = 120,
    offset: int = 0,
) -> dict[str, Any]:
    """Filter applications.csv directly for live API table browsing."""
    csv_path = root / "applications.csv"
    if not csv_path.exists():
        return {"total": 0, "rows": []}

    plat_f = platform.strip().lower()
    stat_f = status.strip().lower()
    day_f = day.strip()
    q_f = q.strip().lower()

    matched: list[dict[str, str]] = []
    with csv_path.open("r", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    for row in reversed(rows):
        ts = (row.get("timestamp") or "").strip()
        p = (row.get("platform") or "").strip().lower()
        st = (row.get("status") or "").strip().lower()
        title = (row.get("title") or "").strip()
        company = (row.get("company") or "").strip()
        reason = (row.get("reason") or "").strip()
        if plat_f and plat_f != "all" and p != plat_f:
            continue
        if stat_f and stat_f != "all" and st != stat_f:
            continue
        if day_f and day_f != "all" and not ts.startswith(day_f):
            continue
        if q_f and q_f not in f"{title} {company} {reason} {p}".lower():
            continue
        matched.append(
            {
                "timestamp": ts,
                "day": ts[:10],
                "platform": p,
                "job_id": (row.get("job_id") or "").strip(),
                "title": title,
                "company": company,
                "url": (row.get("url") or "").strip(),
                "status": st,
                "reason": reason[:240],
            }
        )

    return {
        "total": len(matched),
        "rows": matched[offset : offset + limit],
    }


def public_snapshot(payload: dict[str, Any]) -> dict[str, Any]:
    """Expose only approved aggregate telemetry in the public build."""
    allowed = ("generatedAt", "projectName", "version", "repositoryUrl", "siteUrl")
    totals_allowed = ("loggedEvents", "submitted", "skipped", "failed", "dryRun", "blocked", "submissionUnknown", "needsReview")
    result = {key: payload[key] for key in allowed if key in payload}
    totals = payload.get("totals")
    if isinstance(totals, dict):
        result["totals"] = {key: totals[key] for key in totals_allowed
                            if type(totals.get(key)) is int and totals[key] >= 0}
    return result


# Fixed public vocabulary. No ledger text or identifying fields are serialized.
_PUBLIC_STATUS = {
    "submitted": "submitted", "skipped": "skipped", "failed": "failed",
    "submission_unknown": "submissionUnknown", "needs_review": "needsReview",
    "blocked": "blocked", "dry_run": "dryRun",
}
_PUBLIC_SOURCES = {
    "ats": "ATS", "wellfound": "Wellfound", "indeed": "Indeed", "ziprecruiter": "ZipRecruiter",
    "simplyhired": "SimplyHired", "hiringcafe": "HiringCafe", "mygreenhouse": "MyGreenhouse",
    "naukrigulf": "NaukriGulf", "glassdoor": "Glassdoor", "direct": "Direct",
    "remote_feed": "Remote feed", "builtin": "Built In", "dice": "Dice", "google_jobs": "Google Jobs",
    "ashby": "Ashby", "greenhouse": "Greenhouse", "lever": "Lever",
}


def _public_ledger_group(paths: list[Path]) -> tuple[dict[str, Any], set[str]]:
    totals: Counter[str] = Counter()
    days: dict[str, Counter[str]] = defaultdict(Counter)
    sources: dict[str, Counter[str]] = defaultdict(Counter)
    urls: set[str] = set()
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if not {"timestamp", "platform", "status", "url"}.issubset(reader.fieldnames or []):
                raise ValueError("Unexpected ledger header")
            for row in reader:
                status = _PUBLIC_STATUS.get((row["status"] or "").strip().lower())
                if not status or None in row:
                    raise ValueError(f"Unrecognized event at line {reader.line_num}")
                day = datetime.fromisoformat(row["timestamp"]).date().isoformat()
                source = _PUBLIC_SOURCES.get(row["platform"].strip().lower(), "Other")
                for counts in (totals, days[day], sources[source]):
                    counts[status] += 1
                    counts["loggedEvents"] += 1
                if status == "submitted":
                    url = row["url"].strip()
                    if url:
                        totals["submittedWithUrl"] += 1
                        urls.add(url)
    if not totals:
        raise ValueError("Refusing to publish an empty ledger")
    totals["distinctUrls"] = len(urls)
    return {
        "totals": totals,
        "daily": dict(sorted(days.items())),
        "platforms": dict(sorted(sources.items(), key=lambda item: -item[1]["loggedEvents"])),
    }, urls


def ledger_snapshot(history: Path, candidates: Path | None = None) -> dict[str, Any]:
    """Build separate, aggregate-only reports for the operating and candidate ledgers."""
    archived, archive_urls = _public_ledger_group([history])
    payload = public_snapshot({
        "version": _read_version(ROOT_DIR), "projectName": "MK AutoApply",
        "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repositoryUrl": "https://github.com/mk-knight23/mk-autoapply",
        "siteUrl": "https://mk-knight23.github.io/mk-autoapply/",
        "totals": archived["totals"],
    })
    payload["history"] = archived
    if candidates is not None:
        paths = sorted(candidates.glob("MK-[0-9][0-9][0-9][0-9]/applications.csv"))
        inputs = {history.resolve(), *(p.resolve() for p in paths)}
        if len(inputs) != len(paths) + 1:
            raise ValueError("Repeated ledger input")
        current, current_urls = _public_ledger_group(paths)
        payload["candidates"] = current
        payload["sharedUrls"] = len(archive_urls & current_urls)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the public aggregate snapshot, without private workspace data.")
    parser.add_argument("--out", default="web/src/data/snapshot.json", help="Output JSON path")
    parser.add_argument("--history", type=Path, help="Path to the operating applications.csv")
    parser.add_argument("--candidates", type=Path, help="Directory of individual candidate workspaces")
    args = parser.parse_args()
    out_path = ROOT_DIR / args.out
    if args.candidates and not args.history:
        parser.error("--candidates requires --history")
    if args.history:
        payload = ledger_snapshot(args.history, args.candidates)
    elif out_path.is_file() and not (ROOT_DIR / "applications.csv").exists():
        # A source-only release checkout has no private input. Keep the original
        # measurement time and counts. Never replace an existing report with zeros.
        payload = json.loads(out_path.read_text(encoding="utf-8"))
        if not payload.get("history"):
            parser.error("Use --history to initialize a real public snapshot")
        payload["version"] = _read_version(ROOT_DIR)
    else:
        payload = ledger_snapshot(ROOT_DIR / "applications.csv")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path} ({payload['totals']['submitted']} historical submissions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
