"""CLI to manage isolated multi-candidate workspaces, onboarding, resumes, schedules, and migration."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import (  # noqa: E402
    CandidateRegistry,
    distribute_shared_jobs,
    ingest_shared_jobs,
    migrate_owner_to_mk0001,
    parse_resume_file,
    preview_owner_migration,
    rollback_owner_migration,
    run_scheduler_tick,
)


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage MK AutoApply multi-candidate workspaces and registry.")
    parser.add_argument("--data-dir", default=None, help="Private data directory (defaults to MK_DATA_DIR or ../mk-autoapply-data).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List candidates.")
    p_list.add_argument("--all", action="store_true", help="Include archived candidates.")

    p_create = sub.add_parser("create", help="Onboard/create a new candidate (restricted to dry-run by default).")
    p_create.add_argument("--name", required=True, help="Full legal name.")
    p_create.add_argument("--email", default="", help="Candidate email.")
    p_create.add_argument("--country", default="", help="Candidate home country.")
    p_create.add_argument("--city", default="", help="Candidate home city.")
    p_create.add_argument("--years", default="", help="Years of experience.")
    p_create.add_argument("--roles", default="", help="Comma-separated target job roles.")
    p_create.add_argument("--resume", default="", help="Optional path to PDF/DOCX resume.")
    p_create.add_argument("--daily-limit", type=int, default=25, help="Daily application limit.")

    for action in ("show", "readiness", "pause", "resume", "stop", "unstop", "archive", "restore"):
        p_act = sub.add_parser(action, help=f"{action.capitalize()} candidate by ID.")
        p_act.add_argument("candidate_id", help="Candidate ID (e.g. MK-0001).")

    p_del = sub.add_parser("delete", help="Permanently delete a candidate workspace (requires --confirm).")
    p_del.add_argument("candidate_id", help="Candidate ID.")
    p_del.add_argument("--confirm", action="store_true", help="Confirm irreversible deletion.")

    p_up = sub.add_parser("upload-resume", help="Attach a resume PDF/DOCX into candidate storage and extract fields.")
    p_up.add_argument("candidate_id", help="Candidate ID.")
    p_up.add_argument("file", help="Path to resume PDF/DOCX.")
    p_up.add_argument("--variant", default="default", help="Variant key (default, ai, client, support).")

    p_parse = sub.add_parser("parse-resume", help="Extract structured suggestions from a PDF/DOCX resume without saving.")
    p_parse.add_argument("file", help="Path to resume PDF/DOCX.")

    p_sched = sub.add_parser("schedule-set", help="Create or update a candidate automation schedule.")
    p_sched.add_argument("candidate_id", help="Candidate ID.")
    p_sched.add_argument("--enabled", action="store_true", default=True, help="Enable schedule.")
    p_sched.add_argument("--disable", action="store_true", help="Disable schedule.")
    p_sched.add_argument("--platforms", default="ats", help="Comma-separated allowed platforms.")
    p_sched.add_argument("--timezone", default="UTC", help="IANA timezone (e.g. Asia/Kolkata, America/New_York).")
    p_sched.add_argument("--start-hour", type=int, default=9, help="Start hour (0-23).")
    p_sched.add_argument("--end-hour", type=int, default=18, help="End hour (0-23).")
    p_sched.add_argument("--daily-limit", type=int, default=25, help="Daily cap.")
    p_sched.add_argument("--mode", choices=["dry_run", "live"], default="dry_run", help="Execution mode.")

    sub.add_parser("schedule-tick", help="Run one fair scheduler evaluation tick across enabled candidates.")

    p_sing = sub.add_parser("shared-ingest", help="Ingest a JSON array of public jobs into the shared catalog.")
    p_sing.add_argument("file", help="Path to JSON array file of public job records.")

    p_sdist = sub.add_parser("shared-distribute", help="Distribute shared public jobs to matching candidates.")
    p_sdist.add_argument("--candidate", action="append", dest="candidates", default=None, help="Target candidate ID(s).")

    p_exp = sub.add_parser("export", help="Export isolated candidate workspace zip.")
    p_exp.add_argument("candidate_id", help="Candidate ID.")
    p_exp.add_argument("--dest", default=None, help="Output directory.")

    sub.add_parser("preview-migration", help="Preview owner migration source counts without modifying files.")

    p_mig = sub.add_parser("migrate-owner", help="Reversibly migrate existing repo-root owner data to MK-0001.")
    p_mig.add_argument("--force", action="store_true", help="Overwrite existing MK-0001 workspace snapshot.")

    p_rb = sub.add_parser("rollback-migration", help="Rollback owner migration using migration_manifest.json.")
    p_rb.add_argument("manifest", help="Path to migration_manifest.json.")

    args = parser.parse_args(argv)
    reg = CandidateRegistry(data_dir=args.data_dir, repo_root=ROOT_DIR)

    if args.command == "list":
        _print_json(reg.list_candidates(include_archived=args.all))
        return 0
    if args.command == "create":
        roles = [r.strip() for r in args.roles.split(",") if r.strip()]
        profile = {
            "country": args.country,
            "city": args.city,
            "yearsOfExperience": args.years,
            "targetRoles": roles,
        }
        created = reg.create_candidate(
            full_name=args.name,
            email=args.email,
            profile={k: v for k, v in profile.items() if v},
            preferences={"target_roles": roles} if roles else {},
            daily_limit=args.daily_limit,
        )
        if args.resume:
            raw_bytes = Path(args.resume).read_bytes()
            reg.upload_resume_bytes(created["candidate_id"], Path(args.resume).name, raw_bytes)
        _print_json(reg.readiness_summary(created["candidate_id"]))
        return 0
    if args.command == "show":
        _print_json(reg.get_candidate(args.candidate_id))
        return 0
    if args.command == "readiness":
        _print_json(reg.readiness_summary(args.candidate_id))
        return 0
    if args.command == "pause":
        _print_json(reg.pause_candidate(args.candidate_id))
        return 0
    if args.command == "resume":
        _print_json(reg.resume_candidate(args.candidate_id))
        return 0
    if args.command == "stop":
        _print_json(reg.stop_candidate(args.candidate_id))
        return 0
    if args.command == "unstop":
        _print_json(reg.unstop_candidate(args.candidate_id))
        return 0
    if args.command == "archive":
        _print_json(reg.archive_candidate(args.candidate_id))
        return 0
    if args.command == "restore":
        _print_json(reg.restore_candidate(args.candidate_id))
        return 0
    if args.command == "delete":
        reg.delete_candidate(args.candidate_id, confirm=args.confirm)
        _print_json({"deleted": args.candidate_id})
        return 0
    if args.command == "upload-resume":
        raw_bytes = Path(args.file).read_bytes()
        res = reg.upload_resume_bytes(args.candidate_id, Path(args.file).name, raw_bytes, variant=args.variant)
        _print_json({"candidate_id": args.candidate_id, **res})
        return 0
    if args.command == "parse-resume":
        _print_json(parse_resume_file(args.file))
        return 0
    if args.command == "schedule-set":
        platforms = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
        sched = reg.upsert_schedule(
            args.candidate_id,
            enabled=not args.disable,
            allowed_platforms=platforms,
            start_hour=args.start_hour,
            end_hour=args.end_hour,
            timezone_name=args.timezone,
            daily_limit=args.daily_limit,
            mode=args.mode,
        )
        _print_json(sched)
        return 0
    if args.command == "schedule-tick":
        _print_json(run_scheduler_tick(reg))
        return 0
    if args.command == "shared-ingest":
        raw_jobs = json.loads(Path(args.file).read_text(encoding="utf-8"))
        if not isinstance(raw_jobs, list):
            raise ValueError("shared-ingest file must contain a JSON array of job objects.")
        _print_json(ingest_shared_jobs(reg, raw_jobs))
        return 0
    if args.command == "shared-distribute":
        _print_json(distribute_shared_jobs(reg, candidate_ids=args.candidates))
        return 0
    if args.command == "export":
        out = reg.export_candidate(args.candidate_id, dest_dir=args.dest)
        _print_json({"candidate_id": args.candidate_id, "archive": str(out)})
        return 0
    if args.command == "preview-migration":
        _print_json(preview_owner_migration(ROOT_DIR, data_dir=reg.data_dir))
        return 0
    if args.command == "migrate-owner":
        _print_json(migrate_owner_to_mk0001(ROOT_DIR, data_dir=reg.data_dir, force=args.force))
        return 0
    if args.command == "rollback-migration":
        _print_json(rollback_owner_migration(args.manifest))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
