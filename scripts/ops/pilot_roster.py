#!/usr/bin/env python3
"""Five-candidate pilot roster: read-only aggregation for the private console.

Combines the canonical candidate registry (~/mk-autoapply-data), the legacy owner
workspace (~/.mk-autoapply-live), the pilot routing/outcome files
(<data-dir>/pilot/*.json) and writes a single PRIVATE roster JSON used by the
private console (/roster) and the pilot readiness reports.

Usage:
    .venv/bin/python scripts/ops/pilot_roster.py --json
    .venv/bin/python scripts/ops/pilot_roster.py --write --report-dir DIR

Never writes into candidate workspaces, never prints contact details unnecessarily,
never activates anything.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.candidates import CandidateRegistry  # noqa: E402

ALLOWED_RESUME_EXTS = {".pdf", ".docx"}

# Platforms tracked in the account inventory (brief: email, LinkedIn, Indeed, ZipRecruiter,
# Wellfound, MyGreenhouse, Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Teamtailor).
INVENTORY_PLATFORMS = [
    "email",
    "linkedin",
    "indeed",
    "ziprecruiter",
    "wellfound",
    "mygreenhouse",
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "smartrecruiters",
    "teamtailor",
]

# How each workspace/ledger platform name maps to an inventory platform.
PLATFORM_ALIASES = {
    "ats": "greenhouse",  # campaign 'ats' usually means ATS boards (Greenhouse/Lever/Ashby)
    "ats_boards": "greenhouse",
    "naukri": "naukri",
    "naukrigulf": "naukrigulf",
    "foundit": "foundit",
    "instahyre": "instahyre",
    "glassdoor": "glassdoor",
    "hiringcafe": "hiringcafe",
    "simplyhired": "simplyhired",
    "dice": "dice",
    "builtin": "builtin",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _ledger_stats(csv_path: Path) -> dict[str, Any]:
    """Stream a workspace applications.csv and return status and platform counts."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo as _ZoneInfo

    today = _dt.now(_ZoneInfo("Asia/Kolkata")).date().isoformat()
    stats: dict[str, Any] = {"events": 0, "submitted": 0, "submitted_today": 0, "skipped": 0, "failed": 0,
                             "unknown": 0, "dry_run": 0, "platforms_submitted": {}, "platforms_events": {},
                             "last_event_at": ""}
    if not csv_path.is_file():
        return stats
    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle):
            stats["events"] += 1
            status = (row.get("status") or "").strip().lower()
            ts = str(row.get("timestamp") or "")
            if ts > stats["last_event_at"]:
                stats["last_event_at"] = ts
            if status == "submitted" and ts[:10] == today:
                stats["submitted_today"] += 1
            plat = (row.get("platform") or "").strip().lower()
            if plat:
                stats["platforms_events"][plat] = stats["platforms_events"].get(plat, 0) + 1
                if status == "submitted":
                    stats["platforms_submitted"][plat] = stats["platforms_submitted"].get(plat, 0) + 1
            if status == "submitted":
                stats["submitted"] += 1
            elif status == "skipped":
                stats["skipped"] += 1
            elif status == "failed":
                stats["failed"] += 1
            elif status in ("submission_unknown", "needs_review"):
                stats["unknown"] += 1
            elif status == "dry_run":
                stats["dry_run"] += 1
    return stats


def _resume_files(ctx) -> list[str]:
    files: list[str] = []
    if ctx.resumes_dir.is_dir():
        files = sorted(p.name for p in ctx.resumes_dir.rglob("*") if p.is_file() and p.suffix.lower() in ALLOWED_RESUME_EXTS)
    if ctx.default_resume_path.is_file() and ctx.default_resume_path.name not in files:
        files.append(ctx.default_resume_path.name)
    return files


def _completeness(profile: dict, answers: dict, resumes: list[str], auth_ok: bool, route: dict, preferences: dict | None = None) -> dict[str, Any]:
    """Definition of 'profile completeness' used across the roster (14 checks)."""
    def has(*keys: str) -> bool:
        return all(str(profile.get(k) or "").strip() for k in keys)

    skills = profile.get("skills") or profile.get("skillsFromTeamPortfolio") or []
    experience = profile.get("experience") or profile.get("previousCompany") or profile.get("currentCompany")
    prefs = preferences or {}
    route_confirmed = bool(route.get("candidate_confirmed")) or route.get("ownership") in {
        "candidate-owner-confirmed", "candidate-owned-confirmed", "owner-confirmed-alias", "owner-confirmed"}
    checks = {
        "full_name": bool(str(profile.get("fullName") or "").strip()),
        "candidate_email": bool(str(profile.get("email") or "").strip()),
        "email_route_confirmed": route_confirmed,
        "phone": bool(str(profile.get("phone") or "").strip()),
        "location": has("city", "country"),
        "headline": bool(str(profile.get("headline") or profile.get("currentTitle") or "").strip()),
        "years_experience": bool(str(profile.get("yearsOfExperience") or "").strip()),
        "target_roles": bool(profile.get("targetRoles") or profile.get("target_roles") or prefs.get("target_roles")),
        "skills": bool(skills),
        "experience_history": bool(experience),
        "education": bool(profile.get("education") or profile.get("degree")),
        "resume": bool(resumes),
        "answer_bank": any(str(v).strip() for v in (answers or {}).values()),
        "authorization": bool(auth_ok),
    }
    passed = sum(1 for v in checks.values() if v)
    return {
        "percent": round(100 * passed / len(checks)),
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "missing": [k for k, v in checks.items() if not v],
    }


def _schedule_for(reg: CandidateRegistry, cid: str) -> dict | None:
    try:
        return reg.get_schedule(cid)
    except Exception:
        return None


def _inventory_for(cid: str, ledger: dict, route: dict, workspace_notes: dict | None = None) -> dict[str, Any]:
    """Classify inventory platforms from evidence (ledger submissions, configured platforms, route)."""
    configured = set()
    notes = workspace_notes or {}
    for p in notes.get("configured_platforms") or []:
        configured.add(str(p).lower())
    subs = {k: v for k, v in (ledger.get("platforms_submitted") or {}).items() if v}
    inv: dict[str, dict[str, str]] = {}

    def classify(platform: str) -> dict[str, str]:
        if platform == "email":
            if route.get("active"):
                return {"status": "existing-verified", "evidence": route.get("evidence") or "route confirmed"}
            if route.get("ownership") == "operator-temporary-proposed":
                return {"status": "candidate-confirmation-required", "evidence": "only a proposed operator-owned routing mailbox; no candidate-owned address on file"}
            return {"status": "missing", "evidence": "no email route on file"}
        if platform in subs:
            return {"status": "existing-verified", "evidence": f"{subs[platform]} submitted application(s) historically"}
        aliases = {v for v in subs if PLATFORM_ALIASES.get(v) == platform}
        if aliases:
            return {"status": "existing-verified", "evidence": f"historical submissions via {sorted(aliases)[0]}: {subs[sorted(aliases)[0]]}"}
        if platform in configured:
            return {"status": "authentication-required", "evidence": "configured platform, no submitted history yet — verify login before use"}
        if platform in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "teamtailor"):
            return {"status": "not-required", "evidence": "ATS boards apply without an account unless the form requires one"}
        if platform in set(notes.get("known_missing") or []) or not configured:
            return {"status": "candidate-confirmation-required", "evidence": notes.get("note") or "no account evidence on file"}
        return {"status": "candidate-confirmation-required", "evidence": "no evidence on file"}

    for platform in INVENTORY_PLATFORMS:
        inv[platform] = classify(platform)
    # additional platforms observed in the ledger (owner history) are listed separately
    extra = {p: {"status": "existing-verified", "evidence": f"{n} submitted"} for p, n in sorted(subs.items())
             if p not in INVENTORY_PLATFORMS and n}
    return {"platforms": inv, "other_platforms_with_history": extra}


def _pending_answers_count(workspace: Path) -> int:
    data = _load_json(workspace / "logs" / "unknown_questions.json", {}) or {}
    try:
        return len(data) if isinstance(data, dict) else len(list(data))
    except Exception:
        return 0


def _next_action(cid: str, candidate_view: dict) -> str:
    stopped = bool(candidate_view.get("stopped"))
    auth = str((candidate_view.get("authorization") or {}).get("status") or "").lower()
    email_ok = bool((candidate_view.get("email_route") or {}).get("address"))
    draft = bool(candidate_view.get("draft"))
    gmail = str(((candidate_view.get("browser") or {}).get("gmail") or {}).get("status") or "")
    if draft and not email_ok:
        return "Await candidate questionnaire (email, resume, experience, consent); do not apply"
    if auth == "pending":
        return "Await candidate consent + authorization; do not apply"
    if auth.startswith("partial"):
        return "Await final candidate authorization, cap confirmation and Gmail OAuth"
    if stopped:
        return "Stopped — owner approval required to resume"
    if gmail == "sign_in_required":
        return "Human: sign in to Gmail in the candidate window; run authorized ATS batches meanwhile"
    return "Ready — monitor batch results; keep within daily cap"


def build_roster(data_dir: Path | str | None = None, legacy_root: Path | str | None = None) -> dict[str, Any]:
    from core.candidates.storage import default_data_dir

    data_dir = Path(data_dir) if data_dir else default_data_dir(REPO_ROOT)
    legacy_root = Path(legacy_root) if legacy_root else (Path.home() / ".mk-autoapply-live")
    reg = CandidateRegistry(data_dir=data_dir, repo_root=REPO_ROOT, create=False)

    pilot_dir = data_dir / "pilot"
    routing_cfg = _load_json(pilot_dir / "email_routing.json", {}) or {}
    outcomes_cfg = _load_json(pilot_dir / "outcomes.json", {}) or {}
    questions_cfg = _load_json(pilot_dir / "pending_questions.json", {}) or {}
    portal_notes = _load_json(pilot_dir / "portal_inventory_notes.json", {}) or {}
    browser_cfg = _load_json(pilot_dir / "browser_readiness.json", {}) or {}
    browser_by_cid = browser_cfg.get("candidates", {})

    routes_by_cid = {r["candidate_id"]: r for r in routing_cfg.get("routes", [])}
    outcomes_by_cid = outcomes_cfg.get("candidates", {})
    candidates: list[dict[str, Any]] = []

    # --- MK-0001: legacy owner workspace (not in the registry)
    owner_profile = _load_json(legacy_root / "profile.json", {}) or {}
    owner_answers = _load_json(legacy_root / "answers.json", {}) or {}
    owner_ledger = _ledger_stats(legacy_root / "applications.csv")
    owner_route = routes_by_cid.get("MK-0001", {"candidate_id": "MK-0001", "address": owner_profile.get("email", ""), "ownership": "candidate-owner-confirmed", "active": True})
    owner_resumes = [p.name for p in (legacy_root / "resumes").rglob("*") if p.is_file() and p.suffix.lower() in ALLOWED_RESUME_EXTS] if (legacy_root / "resumes").is_dir() else []
    if (legacy_root / "resume.pdf").is_file():
        owner_resumes.append("resume.pdf")
    owner_cfg_roles = []
    cfg_path = legacy_root / "config.yaml"
    if cfg_path.is_file():
        try:
            import yaml  # type: ignore
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            owner_cfg_roles = [str(r) for r in (cfg.get("target_roles") or [])]
        except Exception:
            owner_cfg_roles = []
    owner_profile_for_completeness = dict(owner_profile)
    if owner_cfg_roles:
        owner_profile_for_completeness.setdefault("targetRoles", owner_cfg_roles)
    if not owner_profile_for_completeness.get("experience"):
        owner_profile_for_completeness["experience"] = owner_profile.get("currentCompany") or owner_profile.get("previousCompany")
    owner_route_view = {"address": owner_route.get("address", ""), "ownership": owner_route.get("ownership", ""),
                        "status": owner_route.get("status", ""), "active": bool(owner_route.get("active", True)),
                        "proposed": owner_route.get("proposed_address", ""), "evidence": owner_route.get("evidence", "owner confirmed")}
    candidates.append({
        "candidate_id": "MK-0001",
        "full_name": owner_profile.get("fullName") or "Musharraf Kazi",
        "role_family": "AI Engineer / Full Stack Engineer",
        "workspace": str(legacy_root),
        "root_kind": "legacy-owner-root",
        "cdp_port": 9222,
        "registry_status": "legacy (no registry row)",
        "is_owner": True,
        "stopped": (legacy_root / "STOP").exists() or (legacy_root / "PAUSE").exists(),
        "draft": False,
        "email_route": owner_route_view,
        "completeness": _completeness(owner_profile_for_completeness, owner_answers, owner_resumes, True, owner_route_view),
        "resume": {"count": len(owner_resumes), "files": owner_resumes, "status": "present" if owner_resumes else "missing"},
        "authorization": {"status": "owner (implicit; no authorization.json in legacy root)",
                          "authorization_mode": "owner_default", "candidate_signature_on_file": False,
                          "live_apply_allowed": True, "consent": "owner"},
        "schedule": None,
        "applications": {k: owner_ledger[k] for k in ("events", "submitted", "skipped", "failed", "unknown")}
        | {"platforms_submitted": owner_ledger["platforms_submitted"]},
        "outcomes": outcomes_by_cid.get("MK-0001", {}),
        "portal_inventory": _inventory_for("MK-0001", owner_ledger, owner_route_view, {
            "configured_platforms": ["ziprecruiter", "mygreenhouse", "wellfound", "indeed", "ats", "naukrigulf", "glassdoor", "hiringcafe", "simplyhired"],
            "note": "Evidence = submitted history in the owner ledger; login state is verified at browser start, not during preparation.",
        }),
        "pending_questions": questions_cfg.get("MK-0001", []),
        "target_roles": owner_cfg_roles[:12],
        "browser": browser_by_cid.get("MK-0001", {"port": 9222, "note": "inactive — owner excluded"}),
        "pending_answers": _pending_answers_count(legacy_root),
        "applications_today": owner_ledger.get("submitted_today", 0),
        "last_event_at": owner_ledger.get("last_event_at", ""),
    })
    candidates[-1]["next_action"] = "Excluded from new campaigns (allowlist) — owner control"

    # --- Registry candidates (MK-0002 … MK-0005)
    for rec in reg.list_candidates(include_archived=False):
        cid = rec["candidate_id"]
        if cid == "MK-0001":
            continue
        ctx = reg.get_context(cid)
        profile = ctx.load_profile()
        answers = ctx.load_answers()
        authorized, auth_reason = ctx.authorization_is_valid()
        route_raw = routes_by_cid.get(cid, {})
        route_view = {
            "address": route_raw.get("address") or str(profile.get("email") or ""),
            "ownership": route_raw.get("ownership") or ("candidate" if profile.get("email") else "unverified"),
            "status": route_raw.get("status") or ("active" if profile.get("email") else "missing"),
            "active": bool(route_raw.get("active")) if route_raw else bool(profile.get("email")),
            "proposed": route_raw.get("proposed_address") or (profile.get("emailRouting") or {}).get("proposedTemp", ""),
            "evidence": route_raw.get("evidence", ""),
            "candidate_email_present": bool(str(profile.get("email") or "").strip()),
            "candidate_confirmed": bool(route_raw.get("candidate_confirmed", False)),
        }
        resumes = _resume_files(ctx)
        ledger = _ledger_stats(ctx.csv_path)
        readiness = reg.readiness_summary(cid)
        sched = _schedule_for(reg, cid)
        notes = portal_notes.get(cid, {})
        candidates.append({
            "candidate_id": cid,
            "full_name": rec["full_name"],
            "role_family": (profile.get("headline") or (profile.get("targetRoles") or [""])[0] or ""),
            "workspace": str(ctx.workspace_dir),
            "root_kind": "canonical-registry",
            "cdp_port": rec["cdp_port"],
            "registry_status": rec["status"],
            "is_owner": bool(rec.get("is_owner")),
            "stopped": ctx.is_stopped(reg.repo_root),
            "draft": bool(profile.get("draft")),
            "email_route": route_view,
            "completeness": _completeness(profile, answers, resumes, authorized, route_view, ctx.load_preferences()),
            "resume": {"count": len(resumes), "files": resumes, "status": "present" if resumes else "missing"},
            "authorization": {"status": rec["authorization_status"], "authorization_valid": authorized,
                              "reason": auth_reason,
                              "authorization_mode": readiness.get("authorization_mode"),
                              "candidate_signature_on_file": bool(readiness.get("candidate_signature_on_file")),
                              "live_apply_allowed": bool(rec.get("live_apply_allowed")),
                              "consent": (ctx.load_authorization().get("candidateConsent") if isinstance(ctx.load_authorization().get("candidateConsent"), str) else
                                          (ctx.load_authorization().get("candidateConsent") or {}).get("status", "none"))},
            "schedule": ({"enabled": bool(sched.get("enabled")), "mode": sched.get("mode"), "daily_limit": sched.get("daily_limit"),
                          "timezone": sched.get("timezone")} if sched else None),
            "applications": {k: ledger[k] for k in ("events", "submitted", "skipped", "failed", "unknown")}
            | {"platforms_submitted": ledger["platforms_submitted"]},
            "outcomes": outcomes_by_cid.get(cid, {}),
            "portal_inventory": _inventory_for(cid, ledger, route_view, notes),
            "pending_questions": questions_cfg.get(cid, []),
            "target_roles": profile.get("targetRoles") or profile.get("target_roles") or [],
            "readiness_pct": readiness.get("readiness_pct"),
            "browser": browser_by_cid.get(cid, {}),
            "pending_answers": _pending_answers_count(ctx.workspace_dir),
            "applications_today": ledger.get("submitted_today", 0),
            "last_event_at": ledger.get("last_event_at", ""),
        })
        candidates[-1]["next_action"] = _next_action(cid, candidates[-1])

    return {
        "generated_at": _now(),
        "data_dir": str(data_dir),
        "legacy_root": str(legacy_root),
        "candidate_count": len(candidates),
        "candidates": candidates,
        "routing_policy": routing_cfg.get("policy", {}),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--legacy-root", default=None)
    ap.add_argument("--json", action="store_true", help="print the roster JSON")
    ap.add_argument("--write", action="store_true", help="write <data-dir>/pilot/roster.json")
    ap.add_argument("--report-dir", default=None, help="write per-candidate readiness markdown here")
    args = ap.parse_args(argv)

    roster = build_roster(args.data_dir, args.legacy_root)
    out_path = Path(roster["data_dir"]) / "pilot" / "roster.json"
    if args.write:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(roster, indent=2), encoding="utf-8")
    if args.report_dir:
        rdir = Path(args.report_dir)
        rdir.mkdir(parents=True, exist_ok=True)
        for c in roster["candidates"]:
            lines = [f"# {c['candidate_id']} — {c['full_name']}", "",
                     f"Role family: {c.get('role_family') or '—'}  ",
                     f"Workspace: `{c['workspace']}`  ",
                     f"Draft: {'yes' if c.get('draft') else 'no'} · Registry status: {c.get('registry_status')}  ",
                     f"Email route: {c['email_route'].get('address') or '(none)'} · {c['email_route'].get('ownership')} · {c['email_route'].get('status')}",
                     f"Proposed (inactive) route: {c['email_route'].get('proposed') or '—'}", "",
                     f"Profile completeness: **{c['completeness']['percent']}%** ({c['completeness']['passed']}/{c['completeness']['total']})", "",
                     "| Check | Status |", "|---|---|"]
            for k, v in c["completeness"]["checks"].items():
                lines.append(f"| {k} | {'yes' if v else 'MISSING'} |")
            lines += ["", f"Resume: {c['resume']['count']} file(s) — {', '.join(c['resume']['files']) or 'none'}", "",
                      f"Authorization: {c['authorization'].get('status')} · live_apply_allowed={c['authorization'].get('live_apply_allowed')}", "",
                      f"Applications: submitted {c['applications']['submitted']} · events {c['applications']['events']}", "",
                      "## Missing information"]
            for q in c.get("pending_questions") or []:
                lines.append(f"- [ ] {q.get('question') if isinstance(q, dict) else q}")
            for m in c["completeness"]["missing"]:
                if not any(str(q).lower().find(m.replace('_', ' ')) >= 0 for q in c.get("pending_questions") or [] if isinstance(q, str)):
                    lines.append(f"- [ ] Missing profile field: `{m}`")
            (rdir / f"{c['candidate_id']}-readiness.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(roster, indent=2))
    else:
        for c in roster["candidates"]:
            print(f"{c['candidate_id']}  {c['full_name']:22s}  {c['completeness']['percent']:3d}%  "
                  f"auth={c['authorization'].get('status',''):20s}  apps={c['applications']['submitted']:5d}  "
                  f"email={c['email_route'].get('address') or '(none)'}")
        if args.write:
            print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
