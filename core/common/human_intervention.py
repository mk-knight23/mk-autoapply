"""Human-in-the-loop intervention system for MK AutoApply.

Purpose
-------
Automation must never destroy an application that a human can still rescue. When a
worker hits something only a person can resolve — a CAPTCHA, a login / OTP wall, an
unknown screening question, a validation error, an uncertain submission — it now:

  1. STOPS the affected worker (the run loop does not navigate to the next job),
  2. PROTECTS the browser tab (TabManager state PROTECTED + intervention record),
  3. PERSISTS a checkpoint describing the job, the step and the blocker,
  4. NOTIFIES the owner immediately (terminal block, notification log, macOS alert),
  5. WAITS indefinitely (no timeout unless explicitly configured) while sending
     reminders at 2 min, 5 min and then every 10 min,
  6. RESOLVES when the owner answers with a simple command (CLI or ``apply_command``),
  7. RESUMES from the same page — verifying the blocker is gone first.

Storage: ``<state dir>/<intervention id>.json`` plus ``pending.json``/``notifications.log``
inside the state dir. Default state dir is ``<candidate workspace>/logs/interventions``
(derived from ``MK_CANDIDATE_STOP_FILE``) or ``$MK_INTERVENTION_ROOT`` when set.

Everything here is fail-open: a defect in this module must never crash an application
run. Callers wrap it in try/except and treat an error as "no intervention".

No secrets are ever written: only job metadata, the blocker label and a field summary.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA = "human_intervention.v1"

DEFAULTS: dict[str, Any] = {
    "HUMAN_INTERVENTION_ENABLED": True,
    "PRESERVE_BLOCKED_TABS": True,
    "PRESERVE_PARTIAL_APPLICATIONS": True,
    "PAUSE_ON_CAPTCHA": True,
    "PAUSE_ON_LOGIN": True,
    "PAUSE_ON_OTP": True,
    "PAUSE_ON_UNKNOWN_QUESTION": True,
    "PAUSE_ON_VALIDATION_ERROR": True,
    "PAUSE_ON_UNCERTAIN_SUBMISSION": True,
    "PAUSE_ON_MANUAL_REVIEW": True,
    # None means "wait forever" — never substitute a number for None.
    "HUMAN_INTERVENTION_TIMEOUT_SECONDS": None,
    "HUMAN_FIRST_REMINDER_SECONDS": 120,
    "HUMAN_SECOND_REMINDER_SECONDS": 300,
    "HUMAN_REPEAT_REMINDER_SECONDS": 600,
    "AUTO_CLOSE_BLOCKED_TABS": False,
    "AUTO_CLOSE_AUTH_TABS": False,
    "AUTO_CLOSE_CAPTCHA_TABS": False,
    "AUTO_CLOSE_PENDING_APPLICATIONS": False,
    "AUTO_SKIP_HUMAN_SOLVABLE_ERRORS": False,
    "CONTINUE_INDEPENDENT_WORKERS": True,
    "RESUME_FROM_CHECKPOINT": True,
    "VERIFY_BEFORE_RESUME": True,
    "PROTECT_MANUAL_INPUT": True,
    "REQUIRE_SUBMISSION_CONFIRMATION": True,
    "PAGE_LOAD_TIMEOUT_SECONDS": 60,
    "SLOW_PORTAL_TIMEOUT_SECONDS": 120,
    "DOCUMENT_UPLOAD_TIMEOUT_SECONDS": 120,
    # Execution mode: supervised (default — human reviews / answers), assisted (fill only,
    # human submits), automatic. Mode is read from this config + env; never switched silently.
    "EXECUTION_MODE": "supervised",
    # Visible review window before an automatic submit in supervised mode (0 disables).
    "SUPERVISED_REVIEW_SECONDS": 30,
}

_BOOL_KEYS = {k for k, v in DEFAULTS.items() if isinstance(v, bool)}
_INT_KEYS = {k for k, v in DEFAULTS.items() if isinstance(v, int) and not isinstance(v, bool)}

ACTIVE_STATUSES = {"waiting", "human_in_control", "verifying_resolution"}
TERMINAL_RESOLUTIONS = {"resolved", "skipped", "closed"}

# Driver result reasons that a human can resolve in the open tab.
_REASON_ISSUE_MAP: tuple[tuple[tuple[str, ...], str], ...] = (
    (("required_field_empty", "unanswered_required_question", "missing_information"), "unknown_question"),
    (("captcha", "recaptcha", "hcaptcha", "turnstile", "challenge"), "captcha"),
    (("needs_login", "login_required", "logged_out", "session_expired", "sign_in"), "authentication"),
    (("email_verification", "verification_required", "verify_email", "verification link",
      "verify your email", "email_verify"), "email_verification"),
    (("otp_required", "otp", "2fa", "verification_code", "verify_phone", "two_factor",
      "confirmation code"), "otp"),
    (("validation_error", "form_validation", "_validation", "invalid_field"), "validation_error"),
    (("submission_unknown", "no_confirmation", "unconfirmed"), "uncertain_submission"),
    (("resume_upload_failed", "upload_failed", "attachment"), "document_upload"),
    (("form_not_ready", "no_submit_button", "unexpected_redirect", "navigation"), "form_problem"),
)

ISSUE_LABELS = {
    "captcha": "CAPTCHA / human verification required",
    "authentication": "Sign-in required (session signed out or expired)",
    "otp": "Verification code (OTP / 2FA) required",
    "email_verification": "Email verification required (click the link in the candidate's inbox)",
    "unknown_question": "A required screening question needs your answer",
    "validation_error": "The form rejected a value and needs your correction",
    "uncertain_submission": "Submission outcome is uncertain — please confirm on the page",
    "document_upload": "Résumé / document upload needs your attention",
    "form_problem": "Application form did not behave as expected",
    "manual_review": "Manual review requested",
}

ISSUE_ACTIONS = {
    "captcha": "Complete the CAPTCHA in the highlighted tab, then reply DONE.",
    "authentication": "Sign in to the platform in the highlighted tab, then reply DONE.",
    "otp": ("Enter the one-time / email verification code in the highlighted tab "
            "(check the candidate's Gmail inbox for the newest code), then reply DONE."),
    "email_verification": ("The application was submitted and the employer now needs the email "
                           "confirmed: open the candidate's Gmail, click the newest verification "
                           "link from this employer, then reply DONE. Do NOT resubmit."),
    "unknown_question": "Answer the highlighted question in the tab (or tell me the answer), then reply DONE.",
    "validation_error": "Fix the highlighted field in the tab, then reply DONE.",
    "uncertain_submission": "Submission outcome is uncertain — check the page in the tab: if the application went through, reply DONE; otherwise reply RETRY.",
    "document_upload": "Attach the correct résumé file in the tab, then reply DONE.",
    "form_problem": "Look at the tab and fix what is blocking the form, then reply DONE.",
    "manual_review": "Review the tab and resolve it, then reply DONE.",
}


# --------------------------------------------------------------------------- #
# Configuration and paths
# --------------------------------------------------------------------------- #
def _coerce(key: str, value: Any) -> Any:
    if value is None:
        return None if key == "HUMAN_INTERVENTION_TIMEOUT_SECONDS" else value
    if key in _BOOL_KEYS:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}
    if key in _INT_KEYS:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return DEFAULTS[key]
    return value


def state_dir() -> Path:
    """Directory holding intervention records for the current candidate/run."""
    env = os.environ.get("MK_INTERVENTION_ROOT")
    if env:
        return Path(env)
    stop_file = os.environ.get("MK_CANDIDATE_STOP_FILE")
    if stop_file:
        return Path(stop_file).parent / "logs" / "interventions"
    root = os.environ.get("MK_ROOT") or os.getcwd()
    return Path(root) / "logs" / "interventions"


def config_file() -> Path:
    return state_dir().parent / "human_intervention_config.json"


def config() -> dict[str, Any]:
    """Effective configuration: defaults <- JSON file <- MK_* env vars."""
    cfg = dict(DEFAULTS)
    path = config_file()
    try:
        if path.is_file():
            raw = json.loads(path.read_text("utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k in DEFAULTS:
                        cfg[k] = _coerce(k, v)
    except Exception:
        pass
    for key in DEFAULTS:
        env_val = os.environ.get(key)
        if env_val is None:
            env_val = os.environ.get("MK_" + key)
        if env_val is not None and env_val != "":
            if env_val.strip().lower() in {"null", "none", "unset"}:
                cfg[key] = None if key == "HUMAN_INTERVENTION_TIMEOUT_SECONDS" else cfg[key]
            else:
                cfg[key] = _coerce(key, env_val)
    return cfg


def is_enabled() -> bool:
    try:
        return bool(config().get("HUMAN_INTERVENTION_ENABLED", True))
    except Exception:
        return True


def page_load_timeout_ms() -> int:
    try:
        return max(5, int(config().get("PAGE_LOAD_TIMEOUT_SECONDS") or 60)) * 1000
    except Exception:
        return 60000


def execution_mode() -> str:
    """'supervised' (default) | 'assisted' | 'automatic' — never switched silently."""
    try:
        mode = str(config().get("EXECUTION_MODE") or "supervised").strip().lower()
    except Exception:
        return "supervised"
    return mode if mode in {"supervised", "assisted", "automatic"} else "supervised"


def supervised_review_window(
    page: Any = None,
    *,
    seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    announce: bool = True,
) -> str:
    """Hold a filled form visible before the Submit click (supervised mode only).

    Returns ``"held"`` when the window ran, ``"skipped"`` when the mode/seconds disable it.
    While ``pause everything`` is active the countdown is suspended indefinitely — the
    window never expires into a submit.
    """
    try:
        cfg = config()
    except Exception:
        return "skipped"
    if str(cfg.get("EXECUTION_MODE") or "").strip().lower() != "supervised":
        return "skipped"
    try:
        if not config_file().is_file():
            # No candidate config file = library/test context: never sleep in a unit test.
            return "skipped"
    except Exception:
        return "skipped"
    try:
        secs = float(cfg.get("SUPERVISED_REVIEW_SECONDS", 0.0) if seconds is None else seconds)
    except (TypeError, ValueError):
        secs = 0.0
    if secs <= 0:
        return "skipped"
    url = str(getattr(page, "url", "") or "") if page is not None else ""
    if announce:
        try:
            print(f"\n🟡 SUPERVISED REVIEW — submitting in {int(secs)}s "
                  f"(reply 'pause everything' to hold). {url[:110]}", flush=True)
        except Exception:
            pass
    start = clock()
    while True:
        while pause_all_requested():
            sleep(1.0)
        if clock() - start >= secs:
            break
        sleep(0.5)
    return "held"


def slow_portal_timeout_s() -> float:
    try:
        return float(max(10, int(config().get("SLOW_PORTAL_TIMEOUT_SECONDS") or 120)))
    except Exception:
        return 120.0


def reminder_offsets(cfg: dict[str, Any] | None = None) -> list[float]:
    """Seconds after creation at which reminders are sent: first, second, then repeat."""
    c = cfg or config()
    first = float(c.get("HUMAN_FIRST_REMINDER_SECONDS") or 120)
    second = float(c.get("HUMAN_SECOND_REMINDER_SECONDS") or 300)
    repeat = float(c.get("HUMAN_REPEAT_REMINDER_SECONDS") or 600)
    offsets: list[float] = []
    if first > 0:
        offsets.append(first)
    if second > first:
        offsets.append(second)
    if repeat > 0:
        base = offsets[-1] if offsets else 0.0
        for step in range(1, 24 * 60):  # up to 10 days of reminders; indefinite waiting
            offsets.append(base + repeat * step)
    return offsets


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #
def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc).isoformat()


def _now_iso() -> str:
    return _iso(time.time())


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), "utf-8")
    os.replace(tmp, path)


def _record_path(int_id: str) -> Path:
    return state_dir() / f"{int_id}.json"


def new_id() -> str:
    return "INT-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


def get(int_id: str) -> dict[str, Any] | None:
    try:
        p = _record_path(str(int_id))
        if not p.is_file():
            return None
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return None


def save(record: dict[str, Any]) -> dict[str, Any]:
    record["updated_at"] = _now_iso()
    _atomic_write(_record_path(str(record["id"])), record)
    return record


def update(int_id: str, **fields: Any) -> dict[str, Any] | None:
    rec = get(int_id)
    if rec is None:
        return None
    rec.update(fields)
    rec = save(rec)
    if str(rec.get("status")) in TERMINAL_RESOLUTIONS:
        _release_tab_protection(rec)
    return rec


def _release_tab_protection(rec: dict[str, Any]) -> None:
    """Owner resolved/skipped/closed: the tab is no longer human-protected.

    Only the human-intervention protection is cleared; a SUBMISSION_PENDING flag set by
    the submission lifecycle is left untouched.
    """
    try:
        from core.common.tab_registration import _manager

        mgr = _manager()
        if mgr is None:
            return
        tabs = mgr._load().get("tabs") or {}
        refs = {str(x) for x in (rec.get("tab_id"), rec.get("tab_ref")) if x}
        for tid, t in tabs.items():
            if tid in refs or str((t or {}).get("target_id") or "") in refs:
                if (t or {}).get("submission_pending"):
                    continue
                mgr._set_state(tid, "ACTIVE", protected=False, manual_review=False,
                               stage="human_resolved")
    except Exception:
        pass


def all_records() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    d = state_dir()
    if not d.is_dir():
        return out
    for p in sorted(d.glob("INT-*.json")):
        try:
            out.append(json.loads(p.read_text("utf-8")))
        except Exception:
            continue
    return out


def pending() -> list[dict[str, Any]]:
    return [r for r in all_records() if str(r.get("status")) in ACTIVE_STATUSES]


def is_tab_protected_ref(tab_ref: str) -> bool:
    """True when a live (pending) intervention owns this browser tab reference."""
    ref = str(tab_ref or "").strip()
    if not ref:
        return False
    for r in pending():
        if str(r.get("tab_ref") or "") == ref:
            return True
    return False


def protected_tab_refs() -> set[str]:
    return {str(r.get("tab_ref")) for r in pending() if r.get("tab_ref")}


def _url_tokens(url: str) -> set[str]:
    """Long numeric tokens (requisition ids, gh_jid/token params) that identify a posting."""
    return {t for t in re.findall(r"\d{6,}", str(url or ""))}


def pending_url_matcher():
    """Build an O(1) url predicate from one snapshot of pending interventions."""
    full_urls: set[str] = set()
    base_urls: set[str] = set()
    tokens: set[str] = set()
    for r in pending():
        ju = str(r.get("job_url") or "").strip().rstrip("/")
        if not ju:
            continue
        full_urls.add(ju)
        base_urls.add(ju.split("?")[0])
        tokens.update(_url_tokens(ju))

    def _matches(url: str) -> bool:
        u = str(url or "").strip().rstrip("/")
        if not u:
            return False
        if u in full_urls or u.split("?")[0] in base_urls:
            return True
        if tokens and (_url_tokens(u) & tokens):
            return True
        return False

    return _matches


def url_has_pending_intervention(url: str) -> bool:
    """True when this posting is already waiting on a human (do not rediscover/re-open it)."""
    return pending_url_matcher()(url)


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
def _desktop_notify(title: str, message: str) -> None:
    """Best-effort macOS notification (silently ignored elsewhere)."""
    if sys.platform != "darwin":
        return
    try:
        script = (
            "display notification "
            + json.dumps(message[:200])
            + " with title "
            + json.dumps(title[:80])
        )
        subprocess.run(["osascript", "-e", script], timeout=4, capture_output=True, check=False)
    except Exception:
        pass


def _terminal_block(rec: dict[str, Any], kind: str = "request") -> str:
    bar = "━" * 46
    issue = rec.get("issue_type", "manual_review")
    head = "🔴 HUMAN INTERVENTION REQUIRED" if kind == "request" else (
        "⏰ HUMAN INTERVENTION STILL WAITING" if kind == "reminder" else "✅ HUMAN INTERVENTION RESOLVED"
    )
    lines = [
        bar,
        head,
        bar,
        f"Intervention: {rec.get('id')}",
        f"Candidate: {rec.get('candidate_id') or 'n/a'}",
        f"Platform: {rec.get('platform') or 'n/a'}",
        f"Company: {rec.get('company') or 'n/a'}",
        f"Position: {rec.get('job_title') or 'n/a'}",
        f"Issue: {ISSUE_LABELS.get(issue, issue)}",
        f"Detail: {rec.get('blocker') or rec.get('issue_type') or ''}",
        f"Step: {rec.get('step') or 'application form'}",
        f"Tab ref: {rec.get('tab_ref') or '(current tab)'}",
        f"Tab URL: {rec.get('tab_url') or rec.get('job_url') or ''}",
        f"Required action: {rec.get('required_action') or ISSUE_ACTIONS.get(issue, 'Resolve it in the tab, then reply DONE.')}",
        "",
        "The tab is protected and has NOT been closed. Previously entered values are intact.",
        f"Reply DONE / RESUME / SKIP / RETRY / CLOSE or run:",
        f"  python scripts/ops/human_intervention.py resume {rec.get('id')}",
        bar,
    ]
    return "\n".join(lines)


def _append_notification(rec: dict[str, Any], kind: str, message: str) -> None:
    try:
        d = state_dir()
        d.mkdir(parents=True, exist_ok=True)
        with (d / "notifications.log").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "at": _now_iso(), "kind": kind, "intervention_id": rec.get("id"),
                "platform": rec.get("platform"), "company": rec.get("company"),
                "job_title": rec.get("job_title"), "issue_type": rec.get("issue_type"),
                "message": message,
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass


def notify(rec: dict[str, Any], kind: str = "request", *, print_block: bool = True) -> str:
    """Emit the notification on every available channel; returns the text block."""
    block = _terminal_block(rec, kind)
    if print_block:
        try:
            print("\n" + block + "\n", flush=True)
        except Exception:
            pass
    issue = ISSUE_LABELS.get(str(rec.get("issue_type")), "Manual review requested")
    if kind == "request":
        title = "MK AutoApply — HUMAN INTERVENTION REQUIRED"
    elif kind == "reminder":
        title = "MK AutoApply — still waiting for you"
    else:
        title = "MK AutoApply — intervention resolved"
    _desktop_notify(title, f"{rec.get('platform') or ''} · {rec.get('company') or ''} — {issue}")
    _append_notification(rec, kind, issue)
    try:
        (state_dir() / "pending.md").write_text(
            "\n\n".join(_terminal_block(r, "request") for r in pending()) or "No pending interventions.\n",
            "utf-8",
        )
    except Exception:
        pass
    return block


# --------------------------------------------------------------------------- #
# Tab protection helpers (Playwright page is duck-typed; never required)
# --------------------------------------------------------------------------- #
def _cdp_port() -> int | None:
    raw = os.environ.get("MK_CDP_PORT")
    try:
        return int(raw) if raw else None
    except (TypeError, ValueError):
        return None


def target_id_for_page(page: Any) -> str:
    """Best-effort Chrome DevTools target id for a live page (used as the tab reference)."""
    if page is None:
        return ""
    port = _cdp_port()
    if not port:
        return ""
    try:
        import urllib.request

        url = str(page.url or "")
        data = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3).read())
        for t in data:
            if t.get("type") == "page" and t.get("url") == url and url:
                return str(t.get("id") or "")
        for t in data:
            if t.get("type") == "page" and url and t.get("url", "").split("?")[0] == url.split("?")[0]:
                return str(t.get("id") or "")
    except Exception:
        return ""
    return ""


def protect_tab(page: Any, *, platform: str = "", candidate_id: str = "") -> str:
    """Mark the live page's TabManager record PROTECTED. Returns the tab id ('' on failure)."""
    try:
        from core.common.tab_registration import tab_id_for_page

        tid = tab_id_for_page(page)
    except Exception:
        tid = ""
    if not tid:
        return ""
    try:
        from core.common.tab_registration import _manager

        mgr = _manager()
        if mgr is not None:
            fields: dict[str, Any] = {"protected": True, "manual_review": True,
                                      "stage": "waiting_for_human"}
            if platform:
                fields["platform"] = platform
            mgr._set_state(tid, "PROTECTED", **fields)
    except Exception:
        pass
    return tid


def protect_tab_ref(tab_ref: str) -> bool:
    """Mark a registry tab (by id OR target id) PROTECTED. Never raises."""
    ref = str(tab_ref or "").strip()
    if not ref:
        return False
    try:
        from core.common.tab_registration import _manager

        mgr = _manager()
        if mgr is None:
            return False
        data = mgr._load()
        tabs = data.get("tabs") or {}
        matched = None
        if ref in tabs:
            matched = ref
        else:
            for tid, rec in tabs.items():
                if str((rec or {}).get("target_id") or "") == ref:
                    matched = tid
                    break
        if matched:
            mgr._set_state(matched, "PROTECTED", protected=True, manual_review=True,
                           stage="waiting_for_human")
            return True
    except Exception:
        pass
    return False


def page_is_protected(page: Any) -> bool:
    """True when this page must not be closed by automation (pending intervention or protected tab)."""
    if page is None:
        return False
    try:
        from core.common.tab_registration import tab_is_protected

        if tab_is_protected(page):
            return True
    except Exception:
        pass
    try:
        tid = target_id_for_page(page)
        if tid and is_tab_protected_ref(tid):
            return True
    except Exception:
        pass
    try:
        rec = getattr(page, "_mk_human_protected", False) if page is not None else False
        if rec:
            if isinstance(rec, str) and rec.startswith("INT-"):
                live = get(rec)
                return bool(live and str(live.get("status")) in ACTIVE_STATUSES)
            return True
    except Exception:
        pass
    return False


# --------------------------------------------------------------------------- #
# Issue classification
# --------------------------------------------------------------------------- #
def issue_type_for(status: str, reason: str) -> str | None:
    """Map a driver result to a human-resolvable issue type, or None when automation can continue."""
    low = f"{status} {reason}".lower()
    for tokens, issue in _REASON_ISSUE_MAP:
        if any(tok in low for tok in tokens):
            return issue
    return None


def needs_human(status: str, reason: str) -> str | None:
    """Public gate: returns the issue type when this outcome must wait for a human."""
    if not is_enabled():
        return None
    issue = issue_type_for(status, reason)
    if issue is None:
        return None
    cfg = config()
    gates = {
        "captcha": "PAUSE_ON_CAPTCHA",
        "authentication": "PAUSE_ON_LOGIN",
        "otp": "PAUSE_ON_OTP",
        "email_verification": "PAUSE_ON_OTP",
        "unknown_question": "PAUSE_ON_UNKNOWN_QUESTION",
        "validation_error": "PAUSE_ON_VALIDATION_ERROR",
        "uncertain_submission": "PAUSE_ON_UNCERTAIN_SUBMISSION",
        "document_upload": "PAUSE_ON_UNKNOWN_QUESTION",
        "form_problem": "PAUSE_ON_MANUAL_REVIEW",
        "manual_review": "PAUSE_ON_MANUAL_REVIEW",
    }
    gate = gates.get(issue)
    if gate and not cfg.get(gate, True):
        return None
    return issue


# --------------------------------------------------------------------------- #
# Request / wait / resolve
# --------------------------------------------------------------------------- #
def request_intervention(
    *,
    platform: str,
    company: str = "",
    job_title: str = "",
    job_url: str = "",
    issue_type: str = "manual_review",
    blocker: str = "",
    required_action: str = "",
    step: str = "",
    page: Any = None,
    candidate_id: str = "",
    checkpoint: dict[str, Any] | None = None,
    already_notified: bool = False,
) -> dict[str, Any] | None:
    """Record a human intervention for a blocked application and notify the owner.

    Idempotent per (tab_ref, job_url, issue_type): a tab that is already waiting is
    updated/returned instead of creating a second intervention.
    """
    if not is_enabled():
        return None
    try:
        tid = protect_tab(page, platform=platform, candidate_id=candidate_id) if page is not None else ""
        tref = target_id_for_page(page) if page is not None else ""
        cid_eff = candidate_id or os.environ.get("MK_CANDIDATE", "")
        norm_url = str(job_url or "").split("?")[0].rstrip("/").lower()
        for existing in pending():
            ex_cid = str(existing.get("candidate_id") or "")
            ex_url = str(existing.get("job_url") or "").split("?")[0].rstrip("/").lower()
            same_job = bool(norm_url and ex_url and ex_url == norm_url and (not cid_eff or not ex_cid or cid_eff == ex_cid))
            if (tref and existing.get("tab_ref") == tref and existing.get("issue_type") == issue_type) or (
                same_job and existing.get("issue_type") == issue_type
            ):
                if page is not None:
                    try:
                        page._mk_human_protected = str(existing.get("id"))
                    except Exception:
                        pass
                return existing
        rec: dict[str, Any] = {
            "schema": SCHEMA,
            "id": new_id(),
            "candidate_id": candidate_id or os.environ.get("MK_CANDIDATE", ""),
            "platform": platform,
            "company": company,
            "job_title": job_title,
            "job_url": job_url,
            "issue_type": issue_type,
            "blocker": (blocker or "")[:300],
            "required_action": required_action or ISSUE_ACTIONS.get(issue_type, "Resolve it in the tab, then reply DONE."),
            "step": step or "application form",
            "tab_ref": tref,
            "tab_id": tid,
            "tab_url": str(getattr(page, "url", "") or "") if page is not None else "",
            "checkpoint": checkpoint or {},
            "status": "waiting",
            "resolution": "",
            "reminders_sent": 0,
            "last_reminder_at": None,
            "created_at": _now_iso(),
            "created_ts": time.time(),
            "updated_at": _now_iso(),
        }
        save(rec)
        protect_tab_ref(tref or tid)
        if page is not None:
            try:
                page._mk_human_protected = str(rec["id"])
            except Exception:
                pass
        if not already_notified:
            notify(rec, "request")
        return rec
    except Exception as exc:  # noqa: BLE001 - fail-open
        try:
            print(f"[human-intervention] request failed: {type(exc).__name__}: {exc}", flush=True)
        except Exception:
            pass
        return None


def pause_all_requested() -> bool:
    return (state_dir() / "PAUSE_ALL").is_file()


def pause_all(reason: str = "") -> None:
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "PAUSE_ALL").write_text(f"paused {_now_iso()} {reason}".strip() + "\n", "utf-8")


def resume_all() -> int:
    """Clear a pause-all and resolve every waiting intervention as resumed."""
    d = state_dir()
    try:
        (d / "PAUSE_ALL").unlink()
    except FileNotFoundError:
        pass
    except Exception:
        pass
    n = 0
    for rec in pending():
        if update(str(rec["id"]), status="resolved", resolution="human_resume_all", resolved_at=_now_iso()):
            n += 1
    return n


def wait_for_resolution(
    int_id: str,
    *,
    poll: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    stop_when: Callable[[], bool] | None = None,
    on_reminder: Callable[[dict[str, Any]], None] | None = None,
    max_polls: int | None = None,
) -> str:
    """Block until the owner resolves the intervention.

    Returns the resolution token: ``resolved`` | ``skipped`` | ``closed`` | ``paused``
    | ``timeout``. ``HUMAN_INTERVENTION_TIMEOUT_SECONDS = None`` (default) waits forever.
    """
    cfg = config()
    timeout = cfg.get("HUMAN_INTERVENTION_TIMEOUT_SECONDS")
    offsets = reminder_offsets(cfg)
    rec = get(int_id)
    if rec is None:
        return "missing"
    started = float(rec.get("created_ts") or clock())
    sent = int(rec.get("reminders_sent") or 0)
    polls = 0
    while True:
        rec = get(int_id) or rec
        status = str(rec.get("status") or "")
        if status in TERMINAL_RESOLUTIONS:
            try:
                notify(rec, "resolved", print_block=False)
            except Exception:
                pass
            return status
        now = clock()
        elapsed = now - started
        while sent < len(offsets) and elapsed >= offsets[sent]:
            sent += 1
            rec = update(int_id, reminders_sent=sent, last_reminder_at=_now_iso(), status="human_in_control") or rec
            try:
                if on_reminder is not None:
                    on_reminder(rec)
                else:
                    notify(rec, "reminder")
            except Exception:
                pass
        if timeout is not None:
            try:
                if elapsed >= float(timeout):
                    return "timeout"
            except (TypeError, ValueError):
                pass
        if pause_all_requested():
            return "paused"
        if stop_when is not None:
            try:
                if stop_when():
                    # STOP/PAUSE is a hold, not a close: the tab and the record stay protected.
                    return "paused"
            except Exception:
                pass
        polls += 1
        if max_polls is not None and polls >= max_polls:
            return "waiting"
        sleep(poll)


# --------------------------------------------------------------------------- #
# Simple human commands
# --------------------------------------------------------------------------- #
_WAIT_WORDS = ("wait", "give me time", "still working", "one moment", "hold on", "not yet")
_RESOLVE_WORDS = ("done", "continue", "resume", "solved", "fixed", "login completed", "captcha completed",
                  "otp completed", "completed", "ok done", "finished")
_SKIP_WORDS = ("skip this application", "skip application", "skip", "skip this one")
_CLOSE_WORDS = ("close this tab", "close tab", "close this one", "close")
_RETRY_WORDS = ("retry", "try again", "reload")
_PAUSE_ALL_WORDS = ("pause everything", "pause all", "stop everything")
_RESUME_ALL_WORDS = ("resume everything", "resume all", "continue everything")
_SHOW_WORDS = ("show pending applications", "show pending", "pending", "list", "what's pending")


def _pick_target(recs: list[dict[str, Any]], text: str) -> tuple[dict[str, Any] | None, str]:
    if not recs:
        return None, "nothing_pending"
    for r in recs:
        if str(r.get("id")).lower() in text:
            return r, ""
    # Match by company / platform / job title mention
    low = text.lower()
    scored = [r for r in recs if (str(r.get("company") or "").lower() and str(r.get("company")).lower() in low)
              or (str(r.get("platform") or "").lower() and str(r.get("platform")).lower() in low)
              or (str(r.get("job_title") or "").lower() and str(r.get("job_title")).lower() in low)]
    if len(scored) == 1:
        return scored[0], ""
    if len(recs) == 1:
        return recs[0], ""
    return None, "ambiguous"


def apply_command(text: str) -> dict[str, Any]:
    """Apply a natural-language human command to the pending interventions."""
    raw = str(text or "").strip()
    low = raw.lower()
    if not low:
        return {"ok": False, "detail": "empty_command"}
    if any(w in low for w in _PAUSE_ALL_WORDS):
        pause_all("human command")
        return {"ok": True, "action": "pause_all", "detail": "All automation paused; protected tabs stay open."}
    if any(w in low for w in _RESUME_ALL_WORDS):
        n = resume_all()
        return {"ok": True, "action": "resume_all", "detail": f"Resumed {n} intervention(s) and cleared pause-all."}
    recs = pending()
    def _has_cmd(words: tuple[str, ...]) -> bool:
        return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low) for w in words)

    if _has_cmd(_SHOW_WORDS) and not _has_cmd(_RESOLVE_WORDS):
        return {"ok": True, "action": "show_pending", "detail": f"{len(recs)} pending intervention(s).",
                "pending": [{"id": r["id"], "platform": r.get("platform"), "company": r.get("company"),
                             "job_title": r.get("job_title"), "issue_type": r.get("issue_type"),
                             "tab_ref": r.get("tab_ref"), "waiting_since": r.get("created_at")} for r in recs]}
    action = None
    resolution = ""
    if _has_cmd(_RESOLVE_WORDS):
        action, resolution = "resume", "human_done"
    elif _has_cmd(_SKIP_WORDS):
        action, resolution = "skip", "human_skip"
    elif _has_cmd(_CLOSE_WORDS):
        action, resolution = "close", "human_close"
    elif _has_cmd(_RETRY_WORDS):
        action, resolution = "retry", "human_retry"
    elif _has_cmd(_WAIT_WORDS):
        return {"ok": True, "action": "wait", "detail": "Still waiting — the tab stays protected."}
    if action is None:
        return {"ok": False, "detail": "unrecognised_command"}
    target, why = _pick_target(recs, low)
    if target is None:
        if why == "ambiguous":
            return {"ok": False, "detail": "ambiguous",
                    "pending": [{"id": r["id"], "platform": r.get("platform"), "company": r.get("company"),
                                 "job_title": r.get("job_title")} for r in recs]}
        return {"ok": False, "detail": "nothing_pending"}
    status = {"resume": "resolved", "retry": "resolved", "skip": "skipped", "close": "closed"}[action]
    update(str(target["id"]), status=status, resolution=resolution, resolved_at=_now_iso())
    try:
        if action == "close" and target.get("tab_ref"):
            close_protected_tab(target["tab_ref"], str(target.get("tab_id") or ""))
    except Exception:
        pass
    return {"ok": True, "action": action, "intervention_id": target["id"], "resolution": resolution,
            "detail": f"{action} applied to {target.get('company')} · {target.get('job_title')}"}


def close_protected_tab(tab_ref: str, tab_id: str = "") -> bool:
    """Close a tab ONLY when the owner explicitly asked to close it."""
    try:
        port = _cdp_port()
        if not port or not tab_ref:
            return False
        import urllib.request

        for tid in {t for t in (tab_ref, tab_id) if t}:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{tid}", timeout=3).read()
                return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def pending_summary() -> str:
    recs = pending()
    if not recs:
        return "No pending human interventions."
    lines = [f"{len(recs)} pending human intervention(s):"]
    for r in recs:
        lines.append(
            f"  {r['id']} | {r.get('platform')} | {r.get('company')} | {r.get('job_title')} | "
            f"{r.get('issue_type')} | tab={r.get('tab_ref') or '-'} | since {r.get('created_at')}"
        )
    return "\n".join(lines)


__all__ = [
    "DEFAULTS", "ISSUE_LABELS", "ISSUE_ACTIONS", "SCHEMA",
    "config", "is_enabled", "state_dir",
    "page_load_timeout_ms", "slow_portal_timeout_s", "reminder_offsets",
    "request_intervention", "wait_for_resolution", "apply_command", "notify",
    "pending", "all_records", "get", "update", "pending_summary",
    "needs_human", "issue_type_for", "page_is_protected", "protect_tab", "protect_tab_ref",
    "target_id_for_page", "pause_all", "resume_all", "pause_all_requested",
    "protected_tab_refs", "is_tab_protected_ref", "close_protected_tab", "new_id",
]
