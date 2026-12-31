"""Apply through Glassdoor / SimplyHired listings via the Indeed engine.

`run.py --platform glassdoor` is discovery-only by design (it predates proof that Indeed
Apply can be driven). This tool consumes those queues and actually submits, using the
shared handoff driver, with the same dedupe and ledger rules as every other platform.

    .venv/bin/python scripts/tools/portal_batch.py simplyhired US --candidate MK-0001 --data-dir ~/.mk-autoapply --config config.yaml --send --target 20
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import shlex
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.candidates import CandidateContext, resolve_candidate_context, validate_candidate_id
from core.candidates import live_gate
from core.common import company_guard
from core.common.browser import get_context
from core.common.logger import log_application
from core.common.throttle import Throttle
from core.platforms.portal_handoff import apply_via_portal
from core.profile.gate import ensure_platform_profile
from core.runner.workers import load_yaml


def load_done(csv_path: Path) -> set[str]:
    """Job ids already submitted or held from an uncertain/failed attempt in the ledger."""
    done: set[str] = set()
    if not csv_path.exists():
        return done
    with csv_path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if (row.get("status") or "").lower() in {
                "submitted",
                "submission_unknown",
                "awaiting_submit",
                "failed",
            } or "after_submit" in (row.get("reason") or "").lower():
                done.add(str(row.get("job_id") or ""))
    return done


def should_release_claim(status: str) -> bool:
    """Release a claim only for simulated dry runs; preserve all live/uncertain claims."""
    return status == "dry_run"


def ledger_status(status: str, *, send: bool) -> str:
    """Record simulated runs as dry_run without altering real submission statuses."""
    return status if send else "dry_run"


def indeed_process_active() -> bool:
    """Fail closed if another Indeed runner or supervisor is visible or cannot be inspected."""
    if os.name != "posix":
        return True
    try:
        output = subprocess.check_output(["ps", "-axo", "pid=,command="], text=True, timeout=5)
        if not output.strip():
            return True
        for line in output.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) < 2:
                continue
            pid_text, command = parts
            if int(pid_text) == os.getpid():
                continue
            args = shlex.split(command)
            if not any(
                arg.endswith(("/scripts/run.py", "/scripts/ops/supervise.py"))
                or arg in ("scripts/run.py", "scripts/ops/supervise.py")
                for arg in args
            ):
                continue
            for index, arg in enumerate(args):
                value = (
                    arg.split("=", 1)[1]
                    if arg.startswith("--platform=")
                    else (args[index + 1] if arg == "--platform" and index + 1 < len(args) else "")
                )
                if "indeed" in value.lower().split(","):
                    return True
        return False
    except (OSError, subprocess.SubprocessError, ValueError):
        return True


def candidate_policy(candidate: CandidateContext, data_dir: Path | None) -> dict[str, int]:
    """Read authoritative per-candidate status and cap from the candidate SQLite registry."""
    if data_dir is not None:
        db = data_dir / "registry.sqlite"
        if db.is_file():
            try:
                with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
                    row = conn.execute(
                        "SELECT status, daily_limit FROM candidates WHERE candidate_id = ?",
                        (candidate.candidate_id,),
                    ).fetchone()
            except sqlite3.Error as exc:
                raise ValueError("Candidate registry unavailable") from exc
            if row:
                if row[0] != "active":
                    raise ValueError("Candidate is not active")
                return {"daily_limit": int(row[1])}
    if getattr(candidate, "is_owner", False) and candidate.candidate_id == "MK-0001":
        return {}
    raise ValueError("Candidate registry record unavailable")


def build_throttle(
    candidate: CandidateContext,
    config: dict,
    root: Path,
    *,
    policy: dict[str, int] | None = None,
) -> Throttle:
    """Create a fresh Throttle honoring config, registry policy, and candidate preferences."""
    settings = config.get("throttle") or {}
    preferences = candidate.load_preferences()
    limits = [int(settings.get("max_per_day", 200))]
    if policy and policy.get("daily_limit") is not None:
        limits.append(int(policy["daily_limit"]))
    if preferences.get("daily_limit") is not None:
        limits.append(int(preferences["daily_limit"]))
    hourly = settings.get("max_per_hour")
    return Throttle(
        min_delay_sec=float(settings.get("min_delay_sec", 2)),
        max_per_day=min(limits),
        max_per_hour=int(hourly) if hourly is not None else None,
        csv_path=str(candidate.csv_path),
        stop_file=str(root / "STOP"),
        pause_file=str(root / "PAUSE"),
    )


def execution_stopped(ctx: CandidateContext, root: Path) -> bool:
    """Return True if STOP or PAUSE is set at the repo root or candidate workspace."""
    return ctx.is_stopped(root) or (root / "PAUSE").exists() or (ctx.workspace_dir / "PAUSE").exists()


def indeed_cooldown_active(root: Path) -> bool:
    """Honor the shared Indeed-account cooldown, failing closed on invalid state."""
    path = root / "logs" / "indeed_cooldown.txt"
    if not path.exists():
        return False
    try:
        deadline = float(path.read_text(encoding="utf-8").strip().splitlines()[0])
        return not math.isfinite(deadline) or deadline > time.time()
    except (OSError, ValueError, IndexError):
        return True


def record_indeed_cooldown(root: Path, minutes: int = 10) -> None:
    """Persist the shared Indeed/SmartApply rate-limit cooldown deadline."""
    path = root / "logs" / "indeed_cooldown.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{time.time() + max(1, int(minutes)) * 60:.0f}\n", encoding="utf-8")


def authorize_submission(
    candidate: CandidateContext,
    root: Path,
    data_dir: Path | None,
    config: dict,
    profile: dict,
    answers: dict,
) -> bool:
    """Recheck candidate, account and limits immediately before clicking submit."""
    try:
        current = resolve_candidate_context(candidate.candidate_id, repo_root=root, data_dir=data_dir)
        if live_gate.allowlist_blocks(data_dir, root, current):
            return False
        if not current.can_submit(send=True, global_root=root)[0] or execution_stopped(current, root):
            return False
        if isinstance(current, CandidateContext):
            data_root = live_gate.data_root_for(data_dir, root, current)
            if not live_gate.live_gate(data_root, current)[0]:
                return False
        if indeed_cooldown_active(root) or indeed_process_active():
            return False
        if any(
            getattr(current, key) != getattr(candidate, key)
            for key in ("workspace_dir", "csv_path", "browser_data_dir", "cdp_port", "profile_path")
        ):
            return False
        if current.load_profile() != profile or current.load_answers() != answers:
            return False
        return build_throttle(current, config, root, policy=candidate_policy(current, data_dir)).can_apply()
    except Exception:
        return False


@contextmanager
def portal_live_lock(data_dir: Path, candidate_id: str):
    """Hold an exclusive non-blocking lock per candidate during live portal batches."""
    if fcntl is None:
        raise RuntimeError("fcntl file locking unavailable")
    cid = validate_candidate_id(candidate_id)
    lock_dir = data_dir.resolve() / ".portal-locks"
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_dir / f"{cid}.lock", flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def main() -> int:
    preliminary = argparse.ArgumentParser(add_help=False)
    preliminary.add_argument("--candidate")
    preliminary.add_argument("--data-dir")
    preliminary.add_argument("--send", action="store_true")
    opts, _ = preliminary.parse_known_args()
    if not opts.send or not opts.candidate or not opts.data_dir:
        return _main()
    try:
        with portal_live_lock(Path(opts.data_dir), opts.candidate):
            return _main()
    except (BlockingIOError, RuntimeError, OSError, ValueError) as exc:
        print(f"Portal live batch unavailable: {exc}")
        return 2


def _main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("portal", choices=["glassdoor", "simplyhired"])
    ap.add_argument("country")
    ap.add_argument("--candidate", default="MK-0001")
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--send", action="store_true")
    ap.add_argument(
        "--never-skip",
        action="store_true",
        help="fill required free-text with a declined-answer marker (N/A), never a fact",
    )
    ap.add_argument("--target", type=int, default=25)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--queue-dir", default=None)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--answers", default=None)
    ap.add_argument("--unknown-questions", default=None)
    ap.add_argument("--cdp-port", type=int, default=None)
    ap.add_argument("--stop-file", default=None)
    args = ap.parse_args()
    config = load_yaml(args.config) if args.config else {}

    data_dir = Path(args.data_dir) if args.data_dir else None
    candidate = resolve_candidate_context(args.candidate, repo_root=ROOT, data_dir=data_dir)
    os.environ["MK_EVIDENCE_DIR"] = str(candidate.evidence_dir)
    if live_gate.allowlist_blocks(args.data_dir, ROOT, candidate):
        print(f"[campaign-allowlist] {candidate.candidate_id} is excluded from active campaigns — halting.")
        return 3
    stop_override = Path(args.stop_file) if args.stop_file else None
    if execution_stopped(candidate, ROOT) or (stop_override is not None and stop_override.exists()):
        print("STOP or PAUSE active")
        return 2
    if args.send and indeed_cooldown_active(ROOT):
        print("Indeed account cooldown active or unreadable; live batch blocked")
        return 2
    allowed, reason = candidate.can_submit(send=args.send, global_root=ROOT)
    if not allowed:
        print(f"Candidate gate blocked: {reason}")
        return 2
    if args.send and isinstance(candidate, CandidateContext):
        data_root = live_gate.data_root_for(args.data_dir, ROOT, candidate)
        gate_ok, gate_reason = live_gate.live_gate(data_root, candidate)
        if not gate_ok:
            print(f"[isolation-gate] {candidate.candidate_id}: live --send blocked ({gate_reason}).", flush=True)
            return 2
    if args.send and indeed_process_active():
        print("Indeed runner active or process inspection unavailable; live batch blocked")
        return 2

    csv_path = Path(args.csv) if args.csv else candidate.csv_path
    queues_dir = Path(args.queue_dir) if args.queue_dir else candidate.queues_dir
    profile_path = Path(args.profile) if args.profile else None
    answers_path_override = Path(args.answers) if args.answers else None
    unknown_path = (
        Path(args.unknown_questions)
        if args.unknown_questions
        else getattr(candidate, "unknown_questions_path", candidate.logs_dir / "unknown_questions.json")
    )
    cdp_port = int(args.cdp_port or candidate.cdp_port or 9222)

    cc = args.country.lower()
    q = queues_dir / f"portal_{args.portal}_{cc}.jsonl"
    if not q.exists():
        print(f"no queue {q}")
        return 2
    records = [json.loads(line) for line in q.read_text(encoding="utf-8").splitlines() if line.strip()]
    done = load_done(csv_path)
    pending = [r for r in records if str(r.get("job_id") or "") not in done][: args.limit]
    print(
        f"{args.portal}/{cc}: {len(records)} queued, {len(done)} known submitted, "
        f"{len(pending)} pending (target {args.target}, send={args.send})"
    )

    profile = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path else candidate.load_profile()
    answers = json.loads(answers_path_override.read_text(encoding="utf-8")) if answers_path_override else candidate.load_answers()
    if args.send:
        status = ensure_platform_profile(
            args.portal,
            profile=profile,
            answers=answers,
            profile_dir=str(candidate.browser_data_dir),
            port=cdp_port,
            send=False,
            allow_populate=False,
            status_path=str(candidate.logs_dir / "profile_status.json"),
        )
        if not status.ready():
            print("Profile gate not ready; live batch blocked")
            return 2

    counts = {"submitted": 0, "skipped": 0, "failed": 0, "awaiting": 0}
    with get_context(profile_dir=str(candidate.browser_data_dir), port=cdp_port, keep_open=True) as (ctx, _page):
        for rec in pending:
            if execution_stopped(candidate, ROOT) or (stop_override is not None and stop_override.exists()):
                print("STOP or PAUSE active; ending batch")
                return 2
            if args.send and indeed_cooldown_active(ROOT):
                print("Indeed account cooldown active or unreadable; ending batch")
                return 2
            if counts["submitted"] >= args.target:
                break
            if args.send:
                if indeed_process_active():
                    print("Indeed runner active or process inspection unavailable; ending batch")
                    return 2
                try:
                    current = resolve_candidate_context(args.candidate, repo_root=ROOT, data_dir=data_dir)
                    if live_gate.allowlist_blocks(args.data_dir, ROOT, current):
                        print(f"[campaign-allowlist] {current.candidate_id} is excluded from active campaigns — ending batch")
                        return 3
                    allowed, cur_reason = current.can_submit(send=True, global_root=ROOT)
                    if not allowed or execution_stopped(current, ROOT):
                        print(f"Candidate no longer authorized: {cur_reason}")
                        return 2
                    if isinstance(current, CandidateContext):
                        data_root = live_gate.data_root_for(args.data_dir, ROOT, current)
                        gate_ok, gate_reason = live_gate.live_gate(data_root, current)
                        if not gate_ok:
                            print(f"[isolation-gate] {current.candidate_id}: live --send blocked ({gate_reason}).", flush=True)
                            return 2
                    policy = candidate_policy(current, data_dir)
                except (KeyError, ValueError, OSError) as exc:
                    print(f"Candidate policy unavailable: {exc}")
                    return 2
                throttle = build_throttle(current, config, ROOT, policy=policy)
                if not throttle.can_apply():
                    print("Application limit, STOP or PAUSE active; ending batch")
                    return 2
            url = rec.get("url") or ""
            title = rec.get("title") or ""
            company = rec.get("company") or ""
            _gate = company_guard.claim_for_application(
                company,
                csv_path=str(csv_path),
                owner=f"{args.portal}-batch",
                title=title,
                url=url,
                job_id=str(rec.get("job_id") or url),
                platform=args.portal,
            )
            if _gate:
                counts["skipped"] += 1
                log_application(
                    platform=args.portal,
                    job_id=str(rec.get("job_id") or url),
                    title=title,
                    company=company,
                    url=url,
                    status="skipped",
                    reason=_gate,
                    csv_path=str(csv_path),
                )
                print(f"[{args.portal.upper()} skip] {title[:50]} @ {company[:20]} ({_gate})", flush=True)
                continue
            try:
                page = ctx.new_page()
            except Exception:
                if not args.send:
                    company_guard.release_company(
                        company,
                        csv_path=str(csv_path),
                        title=title,
                        url=url,
                        job_id=str(rec.get("job_id") or url),
                    )
                raise
            try:
                if execution_stopped(candidate, ROOT):
                    raise RuntimeError("STOP or PAUSE active")
                res = apply_via_portal(
                    page,
                    url,
                    args.portal,
                    answers,
                    profile,
                    send=args.send,
                    assisted=False,
                    answers_path=str(unknown_path),
                    never_skip=args.never_skip,
                    csv_path=str(csv_path),
                    job_title=title,
                    company=company,
                    listing_url=url,
                    pre_submit_check=lambda: authorize_submission(
                        candidate, ROOT, data_dir, config, profile, answers
                    ),
                )
            except Exception as exc:
                res = {"status": "failed", "reason": f"exception:{str(exc)[:60]}"}

            status = res.get("status", "failed")
            reason = res.get("reason", "")
            if status == "submitted":
                counts["submitted"] += 1
            elif status == "awaiting_submit":
                counts["awaiting"] += 1
            elif status == "skipped":
                counts["skipped"] += 1
            else:
                counts["failed"] += 1

            print(
                f"[{args.portal.upper()} sent={counts['submitted']}/{args.target} "
                f"skip={counts['skipped']} fail={counts['failed']}] {status}: {title[:52]} @ {company[:20]}"
                f" ({reason[:44]})",
                flush=True,
            )

            log_application(
                platform=args.portal,
                job_id=str(rec.get("job_id") or url),
                title=title,
                company=company,
                url=url,
                status=ledger_status(status, send=args.send),
                reason=reason,
                application_id=str(res.get("application_id") or ""),
                csv_path=str(csv_path),
            )
            if not args.send or (should_release_claim(status) and "after_submit" not in reason.lower()):
                company_guard.release_company(
                    company,
                    csv_path=str(csv_path),
                    title=title,
                    url=url,
                    job_id=str(rec.get("job_id") or url),
                )
            if status == "blocked" or any(
                term in reason.lower() for term in ("captcha", "challenge", "login_required", "rate_limit", "account_cap")
            ):
                if args.send and "rate_limit" in reason.lower():
                    record_indeed_cooldown(ROOT)
                    print("rate limit recorded — 10 minute Indeed/SmartApply cooldown saved")
                print("\n!! platform block or account gate — stopping this batch (preserving tab)")
                _protected = False
                try:
                    from core.common import human_intervention as _hi
                    from core.common.tab_registration import tab_is_protected

                    _protected = bool(_hi.page_is_protected(page) or tab_is_protected(page))
                except Exception:
                    _protected = True
                if not _protected:
                    try:
                        page.close()
                    except Exception:
                        pass
                return 2
            if status not in ("awaiting_submit", "submission_unknown", "blocked"):
                _protected = False
                try:
                    from core.common import human_intervention as _hi
                    from core.common.tab_registration import tab_is_protected

                    _protected = bool(_hi.page_is_protected(page) or tab_is_protected(page))
                except Exception:
                    _protected = False
                if not _protected:
                    try:
                        page.close()
                    except Exception:
                        pass
        # never browser.close() on a CDP attach
    print("\nSummary:", counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
