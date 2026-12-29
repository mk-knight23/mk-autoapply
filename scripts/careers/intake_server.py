#!/usr/bin/env python3
"""MK Careers — public candidate intake service (stdlib only, local preview).

Stores candidate registrations from the public website in a private SQLite
database plus private résumé files, and gives the operator a token-gated inbox
to review and import a submission into a candidate workspace.

Run:
    .venv/bin/python scripts/careers/intake_server.py --port 8795

Environment:
    CAREERS_INTAKE_DIR     private storage directory (default ~/.mk-careers-intake)
    CAREERS_ADMIN_TOKEN    token for the operator endpoints (/intake-admin, /api/intake/admin/*)
    CAREERS_DATA_DIR       candidate data root that admin "import" writes to; import is
                           refused when unset (never guesses the production root)
    CAREERS_ALLOWED_ORIGINS  comma-separated browser origins allowed to POST /api/intake

Privacy: résumé bytes are stored under <dir>/resumes with 0600 permissions; nothing
is served publicly; logs never contain résumé content or full contact details.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

MAX_BODY_BYTES = 8 * 1024 * 1024          # JSON envelope
MAX_RESUME_BYTES = 5 * 1024 * 1024         # decoded résumé
RATE_LIMIT_PER_HOUR = 20
ALLOWED_RESUME_EXT = {"application/pdf": "pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx"}
EXT_ALLOWED = {"pdf", "docx"}
REF_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
WORK_ARRANGEMENTS = {"Remote", "Hybrid", "On-site", "Flexible"}

STATUSES = ("new", "awaiting_review", "contacted", "call_booked", "waitlisted", "approved", "declined", "imported")

SCHEMA = """
CREATE TABLE IF NOT EXISTS intake (
    reference TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    full_name TEXT NOT NULL,
    email TEXT NOT NULL,
    email_norm TEXT NOT NULL,
    phone TEXT NOT NULL,
    city TEXT NOT NULL,
    country TEXT NOT NULL,
    employment_status TEXT NOT NULL DEFAULT '',
    years_experience REAL,
    current_role TEXT NOT NULL DEFAULT '',
    desired_roles TEXT NOT NULL DEFAULT '',
    work_arrangement TEXT NOT NULL DEFAULT '',
    linkedin TEXT NOT NULL DEFAULT '',
    github TEXT NOT NULL DEFAULT '',
    portfolio TEXT NOT NULL DEFAULT '',
    consent INTEGER NOT NULL DEFAULT 0,
    consent_version TEXT NOT NULL DEFAULT '',
    consent_at TEXT NOT NULL DEFAULT '',
    resume_path TEXT NOT NULL DEFAULT '',
    resume_filename TEXT NOT NULL DEFAULT '',
    resume_bytes INTEGER NOT NULL DEFAULT 0,
    resume_sha256 TEXT NOT NULL DEFAULT '',
    imported_candidate_id TEXT NOT NULL DEFAULT '',
    operator_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_intake_email ON intake (email_norm);
CREATE INDEX IF NOT EXISTS idx_intake_status ON intake (status);
CREATE TABLE IF NOT EXISTS intake_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL,
    at TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_reference() -> str:
    """Opaque, non-sequential registration reference (no personal data)."""
    return "MK-C-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(6))


def _clean(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def validate_submission(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate and normalise an intake payload. Returns (clean, field_errors)."""
    errors: dict[str, str] = {}
    if not isinstance(payload, dict):
        return {}, {"_": "payload must be a JSON object"}

    submission_id = _clean(payload.get("submission_id"), 80)
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", submission_id or ""):
        errors["submission_id"] = "missing or malformed submission id"

    full_name = _clean(payload.get("full_name"), 120)
    if len(full_name) < 2:
        errors["full_name"] = "full name is required"

    email = _clean(payload.get("email"), 200)
    if not EMAIL_RE.match(email):
        errors["email"] = "a valid email address is required"

    phone = _clean(payload.get("phone"), 40)
    digits = re.sub(r"\D", "", phone)
    if not (7 <= len(digits) <= 15):
        errors["phone"] = "phone number with country code is required"

    city = _clean(payload.get("city"), 80)
    country = _clean(payload.get("country"), 80)
    if len(city) < 2:
        errors["city"] = "city is required"
    if len(country) < 2:
        errors["country"] = "country is required"

    employment_status = _clean(payload.get("employment_status"), 60)
    if not employment_status:
        errors["employment_status"] = "current situation is required"

    try:
        years = float(payload.get("years_experience", ""))
    except (TypeError, ValueError):
        years = -1
        errors["years_experience"] = "years of experience must be a number"
    if years != -1 and not (0 <= years <= 50):
        errors["years_experience"] = "years of experience must be between 0 and 50"

    desired_roles = _clean(payload.get("desired_roles"), 200)
    if len(desired_roles) < 2:
        errors["desired_roles"] = "desired roles are required"

    work_arrangement = _clean(payload.get("work_arrangement"), 20)
    if work_arrangement not in WORK_ARRANGEMENTS:
        errors["work_arrangement"] = "work arrangement must be Remote, Hybrid, On-site or Flexible"

    for key in ("linkedin", "github", "portfolio"):
        val = _clean(payload.get(key), 300)
        if val and not re.fullmatch(r"https?://[^\s]+", val):
            errors[key] = f"{key} must be a full http(s) link"

    if payload.get("consent") is not True:
        errors["consent"] = "explicit consent is required to register"

    resume = payload.get("resume") or {}
    filename = _clean(resume.get("filename"), 160)
    ext = ""
    if filename.lower().endswith(".pdf"):
        ext = "pdf"
    elif filename.lower().endswith(".docx"):
        ext = "docx"
    if not ext:
        errors["resume"] = "a PDF or DOCX résumé is required"
    if not errors:
        try:
            raw = base64.b64decode(resume.get("base64") or "", validate=True)
        except Exception:
            raw = b""
            errors["resume"] = "résumé upload could not be read"
        if raw and len(raw) > MAX_RESUME_BYTES:
            errors["resume"] = "résumé must be 5 MB or smaller"
        elif raw:
            if ext == "pdf" and not raw.startswith(b"%PDF-"):
                errors["resume"] = "that file is not a valid PDF"
            elif ext == "docx" and not raw.startswith(b"PK\x03\x04"):
                errors["resume"] = "that file is not a valid DOCX"
            resume["_raw"] = raw

    clean = {
        "submission_id": submission_id,
        "full_name": full_name,
        "email": email,
        "email_norm": email.lower(),
        "phone": phone,
        "city": city,
        "country": country,
        "employment_status": employment_status,
        "years_experience": years,
        "current_role": _clean(payload.get("current_role"), 120),
        "desired_roles": desired_roles,
        "work_arrangement": work_arrangement,
        "linkedin": _clean(payload.get("linkedin"), 300),
        "github": _clean(payload.get("github"), 300),
        "portfolio": _clean(payload.get("portfolio"), 300),
        "consent": 1 if payload.get("consent") is True else 0,
        "consent_version": _clean(payload.get("consent_version"), 60) or "privacy-2026-12-28",
        "resume_filename": filename,
        "resume_ext": ext,
        "resume_raw": resume.get("_raw", b""),
    }
    return clean, errors


class IntakeStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or os.environ.get("CAREERS_INTAKE_DIR") or (Path.home() / ".mk-careers-intake")).expanduser()
        self.db_path = self.root / "intake.db"
        self.resume_dir = self.root / "resumes"
        self._init()

    def _connect(self) -> sqlite3.Connection:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        return conn

    def _init(self) -> None:
        conn = self._connect()
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.resume_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        finally:
            conn.close()

    def event(self, conn: sqlite3.Connection, reference: str, event: str, detail: str = "") -> None:
        conn.execute(
            "INSERT INTO intake_events (reference, at, event, detail) VALUES (?, ?, ?, ?)",
            (reference, _now(), event, detail[:300]),
        )

    def create(self, clean: dict[str, Any]) -> tuple[str, str]:
        """Store a validated submission. Returns (status, reference).

        ``status`` is 'created', 'duplicate_submission' (same submission id) or
        'duplicate_email' (an active registration already exists for the address).
        """
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT reference FROM intake WHERE submission_id = ?", (clean["submission_id"],)).fetchone()
            if row:
                conn.execute("ROLLBACK")
                return "duplicate_submission", str(row["reference"])
            existing = conn.execute(
                "SELECT reference FROM intake WHERE email_norm = ? AND status NOT IN ('declined') ORDER BY created_at DESC LIMIT 1",
                (clean["email_norm"],),
            ).fetchone()
            if existing:
                conn.execute("ROLLBACK")
                return "duplicate_email", str(existing["reference"])
            reference = new_reference()
            for _ in range(5):
                if not conn.execute("SELECT 1 FROM intake WHERE reference = ?", (reference,)).fetchone():
                    break
                reference = new_reference()
            raw: bytes = clean.get("resume_raw") or b""
            filename = f"{reference}-{secrets.token_hex(4)}.{clean.get('resume_ext') or 'pdf'}"
            path = self.resume_dir / filename
            if raw:
                path.write_bytes(raw)
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
            now = _now()
            conn.execute(
                """INSERT INTO intake (reference, submission_id, created_at, updated_at, status, full_name, email, email_norm,
                   phone, city, country, employment_status, years_experience, current_role, desired_roles, work_arrangement,
                   linkedin, github, portfolio, consent, consent_version, consent_at, resume_path, resume_filename,
                   resume_bytes, resume_sha256, operator_note)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    reference, clean["submission_id"], now, now, "new", clean["full_name"], clean["email"], clean["email_norm"],
                    clean["phone"], clean["city"], clean["country"], clean["employment_status"], clean["years_experience"],
                    clean["current_role"], clean["desired_roles"], clean["work_arrangement"], clean["linkedin"], clean["github"],
                    clean["portfolio"], clean["consent"], clean["consent_version"], now if clean["consent"] else "",
                    str(path) if raw else "", clean["resume_filename"], len(raw), hashlib.sha256(raw).hexdigest(),
                    clean.get("operator_note", ""),
                ),
            )
            self.event(conn, reference, "received", "registration stored")
            conn.execute("COMMIT")
            return "created", reference
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def get(self, reference: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM intake WHERE reference = ?", (reference,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list(self, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if status:
                rows = conn.execute("SELECT * FROM intake WHERE status = ? ORDER BY created_at DESC LIMIT ?", (status, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM intake ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def set_status(self, reference: str, status: str, *, candidate_id: str = "", note: str = "") -> dict[str, Any]:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM intake WHERE reference = ?", (reference,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError(reference)
            conn.execute(
                "UPDATE intake SET status = ?, updated_at = ?, imported_candidate_id = CASE WHEN ? != '' THEN ? ELSE imported_candidate_id END, "
                "operator_note = CASE WHEN ? != '' THEN ? ELSE operator_note END WHERE reference = ?",
                (status, _now(), candidate_id, candidate_id, note, note[:500], reference),
            )
            self.event(conn, reference, "status", f"{row['status']} -> {status}{(' (' + candidate_id + ')') if candidate_id else ''}")
            conn.execute("COMMIT")
            out = self.get(reference)
            return out or {}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def stats(self) -> dict[str, int]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM intake GROUP BY status").fetchall()
            return {str(r["status"]): int(r["n"]) for r in rows}
        finally:
            conn.close()


# --------------------------------------------------------------------------- HTTP

_RATE: dict[str, list[float]] = {}


def _rate_ok(ip: str) -> bool:
    now = time.time()
    window = [t for t in _RATE.get(ip, []) if now - t < 3600]
    if len(window) >= RATE_LIMIT_PER_HOUR:
        _RATE[ip] = window
        return False
    window.append(now)
    _RATE[ip] = window
    return True


ADMIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MK Careers — Candidate intake</title>
<style>
 body{font:15px/1.5 system-ui,-apple-system,"Plus Jakarta Sans",sans-serif;background:#FFFCF5;color:#20201E;margin:0}
 header{background:#FFFCF5;border-bottom:1px solid #E9E1D0;padding:14px 28px;display:flex;justify-content:space-between;align-items:center}
 header b{font-family:Georgia,"Instrument Serif",serif;font-weight:400;font-size:22px}
 header span{font-size:12px;color:#65635E;letter-spacing:.08em;text-transform:uppercase}
 main{max-width:1180px;margin:0 auto;padding:24px 28px 60px}
 h1{font-family:Georgia,serif;font-weight:400;font-size:32px;margin:0 0 4px}
 .sub{color:#65635E;margin:0 0 20px}
 .stats{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:18px}
 .chip{background:#fff;border:1px solid #E9E1D0;border-radius:999px;padding:6px 12px;font-size:13px}
 .chip b{font-variant-numeric:tabular-nums}
 table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #E9E1D0;border-radius:14px;overflow:hidden;font-size:13.5px}
 th{text-align:left;font-size:11.5px;text-transform:uppercase;letter-spacing:.07em;color:#65635E;padding:10px 12px;border-bottom:1px solid #E9E1D0;background:#F8F6F0}
 td{padding:10px 12px;border-bottom:1px solid #E9E1D0;vertical-align:top}
 tr:last-child td{border-bottom:0}
 .ref{font-family:ui-monospace,Menlo,monospace;font-size:12.5px}
 .badge{display:inline-block;border-radius:99px;padding:2px 9px;font-size:11.5px;font-weight:600;background:#F2EDE1;color:#65635E}
 .badge.new,.badge.awaiting_review{background:#FBF1DC;color:#93620B}
 .badge.approved,.badge.imported,.badge.contacted{background:#E7F4EE;color:#167653}
 .badge.declined{background:#FBEBEE;color:#A33446}
 button{font:inherit;font-size:12.5px;padding:6px 11px;border-radius:999px;border:1px solid #D9CEB4;background:#fff;cursor:pointer}
 button.primary{background:linear-gradient(180deg,#F1D77F,#D4AF37);border-color:#D4AF37;font-weight:600}
 button:disabled{opacity:.5;cursor:not-allowed}
 .msg{margin:12px 0;padding:10px 14px;border-radius:10px;background:#EAF1F9;color:#2E5A88;font-size:13px;display:none}
 .empty{padding:28px;color:#65635E;text-align:center}
</style></head><body>
<header><b>MK Careers — Candidate intake</b><span>Operator inbox · local preview</span></header>
<main>
<h1>Registrations</h1>
<p class="sub">Private intake store. Importing creates a candidate workspace with authorization pending.</p>
<div class="stats" id="stats"></div>
<div class="msg" id="msg" role="status"></div>
<table><thead><tr><th>Reference</th><th>Candidate</th><th>Target roles</th><th>Location</th><th>Received</th><th>Status</th><th>Résumé</th><th></th></tr></thead>
<tbody id="rows"><tr><td colspan="8" class="empty">Loading…</td></tr></tbody></table>
</main>
<script>
const token = new URLSearchParams(location.search).get('token') || '';
const H = { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' };
const msg = (t) => { const m = document.getElementById('msg'); m.textContent = t; m.style.display = 'block'; };
async function load(){
  const r = await fetch('/api/intake/admin/list', { headers: H });
  if (!r.ok) { document.getElementById('rows').innerHTML = '<tr><td colspan="8" class="empty">Unauthorized or unavailable.</td></tr>'; return; }
  const d = await r.json();
  document.getElementById('stats').innerHTML = Object.entries(d.stats).map(([k,v]) => `<span class="chip">${k} <b>${v}</b></span>`).join('') || '<span class="chip">no registrations yet</span>';
  const rows = d.items.map(i => `<tr>
    <td class="ref">${i.reference}</td>
    <td><b>${esc(i.full_name)}</b><br><small>${esc(i.email)}<br>${esc(i.phone)}</small></td>
    <td>${esc(i.desired_roles)}</td>
    <td>${esc(i.city)}, ${esc(i.country)}</td>
    <td>${esc(i.created_at.slice(0,16).replace('T',' '))}</td>
    <td><span class="badge ${esc(i.status)}">${esc(i.status)}</span></td>
    <td>${i.resume_bytes ? Math.max(1, Math.round(i.resume_bytes/1024)) + ' KB' : '—'}</td>
    <td>${i.imported_candidate_id ? '<b>'+esc(i.imported_candidate_id)+'</b>' : `<button onclick="act('import','${i.reference}')">Import</button>`}</td>
  </tr>`).join('');
  document.getElementById('rows').innerHTML = rows || '<tr><td colspan="8" class="empty">No registrations yet.</td></tr>';
}
function esc(s){ return String(s??'').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
async function act(kind, ref){
  try {
    const r = await fetch('/api/intake/admin/' + kind, { method:'POST', headers: H, body: JSON.stringify({ reference: ref }) });
    const d = await r.json();
    msg(r.ok ? ('Done: ' + JSON.stringify(d)) : ('Could not complete: ' + (d.error || r.status)));
  } catch (e) { msg('Request failed: ' + e); }
  load();
}
load();
</script></body></html>"""


class IntakeHandler(BaseHTTPRequestHandler):
    server_version = "MKCareersIntake/1.0"
    store: IntakeStore
    admin_token: str = ""
    allowed_origins: tuple[str, ...] = ()

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        sys.stderr.write("[intake] " + (fmt % args) + "\n")

    # ---- helpers
    def _json(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def _html(self, html: str, status: int = 200) -> None:
        raw = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(raw)

    def _token_ok(self, query: dict[str, list[str]]) -> bool:
        if not self.admin_token:
            return False
        supplied = ""
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        if not supplied:
            supplied = (query.get("token") or [""])[0].strip()
        return bool(supplied) and secrets.compare_digest(supplied, self.admin_token)

    def _cors(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if origin and (origin in self.allowed_origins or not self.allowed_origins):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("request body missing or too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("body is not valid JSON")
        if not isinstance(data, dict):
            raise ValueError("body must be a JSON object")
        return data

    # ---- GET
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path in ("/api/intake/health", "/health"):
            return self._json({"ok": True, "service": "mk-careers-intake", "storage": "ready"})
        if parsed.path in ("/intake-admin", "/intake-admin/"):
            if not self._token_ok(qs):
                return self._html("<p>Unauthorized. Append ?token=&lt;admin token&gt;.</p>", 401)
            return self._html(ADMIN_HTML)
        if parsed.path == "/api/intake/admin/list":
            if not self._token_ok(qs):
                return self._json({"ok": False, "error": "unauthorized"}, 401)
            status = (qs.get("status") or [""])[0].strip()
            items = self.store.list(status=status, limit=200)
            safe = [{k: v for k, v in row.items() if k not in {"resume_path"}} for row in items]
            return self._json({"ok": True, "items": safe, "stats": self.store.stats()})
        if parsed.path == "/api/intake/admin/item":
            if not self._token_ok(qs):
                return self._json({"ok": False, "error": "unauthorized"}, 401)
            ref = (qs.get("reference") or [""])[0].strip()
            row = self.store.get(ref)
            if not row:
                return self._json({"ok": False, "error": "not found"}, 404)
            return self._json({"ok": True, "item": {k: v for k, v in row.items() if k != "resume_path"}})
        return self._json({"ok": False, "error": "not found"}, 404)

    # ---- POST
    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/intake":
            ip = self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or (self.client_address[0] if self.client_address else "?")
            if not _rate_ok(ip):
                return self._json({"ok": False, "error": "Too many registrations from this connection. Please try again later."}, 429)
            try:
                payload = self._read_json()
            except ValueError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
            clean, errors = validate_submission(payload)
            if errors:
                return self._json({"ok": False, "error": "Some details need attention.", "fields": errors}, 400)
            status, reference = self.store.create(clean)
            if status == "duplicate_submission":
                return self._json({"ok": False, "duplicate": True, "reference": reference, "error": "This registration was already received."}, 409)
            if status == "duplicate_email":
                return self._json({"ok": False, "duplicate": True, "reference": reference, "error": "A registration already exists for this email address."}, 409)
            return self._json({"ok": True, "reference": reference}, 201)
        if parsed.path.startswith("/api/intake/admin/"):
            if not self._token_ok(qs):
                return self._json({"ok": False, "error": "unauthorized"}, 401)
            action = parsed.path.rsplit("/", 1)[-1]
            try:
                payload = self._read_json()
            except ValueError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
            reference = _clean(payload.get("reference"), 40)
            row = self.store.get(reference) if reference else None
            if not row:
                return self._json({"ok": False, "error": "not found"}, 404)
            if action == "status":
                try:
                    updated = self.store.set_status(reference, str(payload.get("status") or ""), note=_clean(payload.get("note"), 300))
                except (ValueError, KeyError) as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                return self._json({"ok": True, "item": {k: v for k, v in updated.items() if k != "resume_path"}})
            if action == "import":
                return self._handle_import(row)
            return self._json({"ok": False, "error": "unknown action"}, 404)
        return self._json({"ok": False, "error": "not found"}, 404)

    def _handle_import(self, row: dict[str, Any]) -> None:
        data_dir = os.environ.get("CAREERS_DATA_DIR", "").strip()
        if not data_dir:
            return self._json({"ok": False, "error": "CAREERS_DATA_DIR is not configured on the server; import refused"}, 409)
        candidates_py = REPO_ROOT / "scripts" / "ops" / "candidates.py"
        cmd = [sys.executable, str(candidates_py), "--data-dir", data_dir, "import-intake", row["reference"]]
        env = dict(os.environ)
        env.setdefault("CAREERS_INTAKE_DIR", str(self.store.root))
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env, cwd=str(REPO_ROOT))
        except Exception as exc:  # pragma: no cover - defensive
            return self._json({"ok": False, "error": f"import failed: {exc}"}, 500)
        if proc.returncode != 0:
            return self._json({"ok": False, "error": (proc.stderr or proc.stdout or "import failed").strip()[-400:]}, 500)
        try:
            result = json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception:
            result = {"raw": proc.stdout[-400:]}
        cid = str(result.get("candidate_id") or "")
        if cid:
            self.store.set_status(row["reference"], "imported", candidate_id=cid)
        return self._json({"ok": True, "candidate_id": cid, "result": result})


def make_server(host: str, port: int, *, store: IntakeStore, admin_token: str, allowed_origins: tuple[str, ...] = ()) -> ThreadingHTTPServer:
    handler = type("BoundIntakeHandler", (IntakeHandler,), {
        "store": store, "admin_token": admin_token, "allowed_origins": allowed_origins,
    })
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MK Careers candidate intake service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8795")))
    ap.add_argument("--print-token", action="store_true", help="print the admin token and exit")
    args = ap.parse_args(argv)

    token = os.environ.get("CAREERS_ADMIN_TOKEN", "").strip()
    store = IntakeStore()
    if args.print_token:
        print(token or "(CAREERS_ADMIN_TOKEN is not set)")
        return 0
    if not token:
        # local preview: create a token file next to the database (0600) so the operator has one
        token_file = store.root / "admin_token.txt"
        if token_file.is_file():
            token = token_file.read_text(encoding="utf-8").strip()
        else:
            token = secrets.token_urlsafe(24)
            token_file.write_text(token + "\n", encoding="utf-8")
            try:
                os.chmod(token_file, 0o600)
            except OSError:
                pass
    origins = tuple(o.strip() for o in os.environ.get("CAREERS_ALLOWED_ORIGINS", "").split(",") if o.strip())
    server = make_server(args.host, args.port, store=store, admin_token=token, allowed_origins=origins)
    print(f"MK Careers intake on http://{args.host}:{args.port}  (store: {store.root})", flush=True)
    print(f"Operator inbox: http://{args.host}:{args.port}/intake-admin?token=<token>  (token file: {store.root / 'admin_token.txt'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
