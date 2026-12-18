"""Serve the compiled MK AutoApply showcase website, live telemetry API, and Private Multi-Candidate Admin Console."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import CandidateRegistry, resolve_candidate_context  # noqa: E402
from core.common.errors import record_suppressed  # noqa: E402
from core.common.metrics import compute_operational_metrics  # noqa: E402
from core.common.milestones import load_ledger, summarize  # noqa: E402
from scripts.ops.milestone import enrich_operational  # noqa: E402
from scripts.web.build_web_data import build_overview_payload, query_applications  # noqa: E402

load_dotenv(ROOT_DIR / ".env")

DIST_DIR = ROOT_DIR / "web" / "dist"

_DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>MK AutoApply — Private Multi-Candidate Operations Console</title>
<style>
 body{font-family:system-ui,-apple-system,sans-serif;margin:24px;background:#060B18;color:#e8ecf4}
 h1{font-size:20px;margin:0 0 4px;color:#fbbf24}
 h2{font-size:15px;margin:22px 0 8px;color:#38bdf8;letter-spacing:.02em}
 .sub{color:#8fa0bd;margin-bottom:14px;font-size:13px}
 table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px;background:#0b1326;border:1px solid #1e2d4a}
 th,td{padding:8px 10px;border-bottom:1px solid #1e2d4a;text-align:left}
 th{color:#8fa0bd;font-weight:600;background:#101a34}
 .bar{height:8px;background:#1c2947;border-radius:4px;overflow:hidden;min-width:90px}
 .bar>span{display:block;height:100%;background:linear-gradient(90deg,#fbbf24,#38bdf8)}
 .ok{color:#5ddc9a}.warn{color:#ffcf5c}.bad{color:#ff7b7b}.mut{color:#8fa0bd}
 button{background:#162544;color:#e8ecf4;border:1px solid #2c4370;border-radius:6px;padding:6px 11px;cursor:pointer;font-size:12px}
 button:hover{background:#213763;border-color:#fbbf24}
 input{background:#0b1326;color:#e8ecf4;border:1px solid #2c4370;border-radius:6px;padding:6px 9px;font-size:12px}
 .ctl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
 .card{background:#0b1326;border:1px solid #1e2d4a;border-radius:10px;padding:12px 14px;margin-top:12px}
 #msg{color:#fbbf24;font-size:13px;min-height:18px;margin:8px 0}
</style></head><body>
<h1>MK AutoApply — Private Operations &amp; Multi-Candidate Console</h1>
<div class="sub">Local private admin API backed by registry.sqlite, candidate workspaces, and append-only ledgers.</div>
<div class="ctl">
 <button onclick="ctl('start_all')">Start all</button>
 <button onclick="ctl('pause_all')">Pause all</button>
 <button onclick="ctl('resume_all')">Resume all</button>
 <button onclick="ctl('retry_recoverable')">Retry recoverable failures</button>
 <span class="mut">Non-owner candidates stay restricted to dry-run until explicitly verified and authorized.</span>
</div>
<div id="msg"></div>

<h2>Managed Candidates</h2>
<div class="card">
 <form id="addForm" class="ctl" onsubmit="return addCandidate(event)">
  <input name="full_name" placeholder="Full Name *" required>
  <input name="email" type="email" placeholder="Email">
  <input name="country" placeholder="Country (e.g. United States)">
  <input name="city" placeholder="City">
  <input name="years" placeholder="Years Exp" style="width:78px">
  <input name="roles" placeholder="Target Roles (comma-separated)" style="width:210px">
  <input name="daily_limit" type="number" value="25" min="1" max="500" style="width:70px">
  <button type="submit">+ Add Candidate</button>
 </form>
 <table id="ctbl"><thead><tr>
  <th>ID</th><th>Candidate</th><th>Readiness</th><th>Mode / Auth</th><th>Submitted</th><th>Events</th><th>Status</th><th>CDP</th><th>Actions</th>
 </tr></thead><tbody></tbody></table>
</div>

<h2>500 / Platform Milestone Scoreboard (Owner / Active Scope)</h2>
<table id="tbl"><thead><tr>
 <th>Platform</th><th>Milestone</th><th>Progress</th><th>Confirmed</th><th>Remaining</th><th>Today</th><th>Week</th>
 <th>Operational</th><th>Duplicates prevented</th><th>Pending / Failed</th><th>Main failure reason</th><th>Blocker</th><th>Last success</th><th></th>
</tr></thead><tbody></tbody></table>

<script>
function cls(s){ if(s==='Target Achieved'||s==='Working'||s==='active'||s==='live_capable')return 'ok'; if(s==='Target Blocked'||s==='Externally Blocked'||s==='archived')return 'bad'; return s==='In Progress'||s==='Partially Working'||s==='paused'||s==='dry_run_only'?'warn':'mut'; }
function esc(s){ return String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
async function loadCandidates(){
  const r = await fetch('/api/candidates'); const d = await r.json();
  const tb = document.querySelector('#ctbl tbody'); tb.innerHTML='';
  if(!d.candidates || !d.candidates.length){
    tb.innerHTML = '<tr><td colspan="9" class="mut">No candidates in registry.sqlite yet — run candidates.py migrate-owner or add one above.</td></tr>';
    return;
  }
  for(const c of d.candidates){
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><b>${esc(c.candidate_id)}</b></td><td>${esc(c.full_name)}<br><span class="mut">${esc(c.email)}</span></td>
     <td><div class="bar"><span style="width:${c.readiness_pct}%"></span></div>${c.readiness_pct}% (resumes:${c.resume_count}, bank:${c.answer_rules_count})</td>
     <td class="${cls(c.execution_mode)}">${esc(c.execution_mode)} · ${esc(c.authorization_status)}</td>
     <td>${c.submitted_count}</td><td>${c.total_events}</td>
     <td class="${cls(c.status)}">${esc(c.status)}${c.stopped?' (STOP)':''}</td>
     <td>:${c.cdp_port}</td>
     <td>
      <button onclick="candAct('${esc(c.candidate_id)}','pause')">Pause</button>
      <button onclick="candAct('${esc(c.candidate_id)}','resume')">Resume</button>
      <button onclick="candAct('${esc(c.candidate_id)}','stop')">Stop</button>
      <button onclick="window.open('/api/candidates/${encodeURIComponent(c.candidate_id)}/report','_blank')">Report</button>
     </td>`;
    tb.appendChild(tr);
  }
}
async function addCandidate(ev){
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const body = Object.fromEntries(fd.entries());
  const r = await fetch('/api/candidates',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d = await r.json();
  document.getElementById('msg').textContent = d.ok ? `Created candidate ${d.candidate.candidate_id}` : (d.message || 'Error');
  if(d.ok) ev.target.reset();
  loadCandidates();
  return false;
}
async function candAct(cid, action){
  const r = await fetch(`/api/candidates/${encodeURIComponent(cid)}/action`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});
  const d = await r.json();
  document.getElementById('msg').textContent = d.message || JSON.stringify(d);
  loadCandidates();
}
async function load(){
  const r = await fetch('/api/milestone'); const d = await r.json();
  document.querySelector('.sub').textContent = `Generated ${d.generated_at} · confirmed total ${d.confirmed_total} / ${d.overall_target} · today ${d.confirmed_today}`;
  const tb = document.querySelector('#tbl tbody'); tb.innerHTML='';
  for(const [name,s] of Object.entries(d.platforms)){
    const tr=document.createElement('tr');
    tr.innerHTML = `<td><b>${esc(name)}</b></td><td class="${cls(s.milestone_status)}">${esc(s.milestone_status)}</td>
     <td><div class="bar"><span style="width:${s.pct}%"></span></div>${s.pct}%</td>
     <td>${s.confirmed_total} / ${s.target}</td><td>${s.remaining}</td><td>${s.confirmed_today}</td><td>${s.confirmed_week}</td>
     <td class="${cls(s.operational_status)}">${esc(s.operational_status)}</td><td>${s.duplicates_prevented}</td>
     <td>${s.pending} / ${s.failed}</td><td class="mut">${esc(s.main_failure_reason)}</td><td class="mut">${esc(s.current_blocker||'')}</td>
     <td class="mut">${esc(s.last_submitted_at||'—')}</td>
     <td><button onclick="ctl('start_platform','${esc(name)}')">Start</button></td>`;
    tb.appendChild(tr);
  }
}
async function ctl(action, platform){
  const r = await fetch('/api/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,platform:platform||''})});
  const d = await r.json(); document.getElementById('msg').textContent = d.message || JSON.stringify(d);
  setTimeout(load, 800);
}
loadCandidates(); load(); setInterval(()=>{loadCandidates(); load();}, 15000);
</script></body></html>"""


def _registry(data_dir: Path | str | None = None) -> CandidateRegistry:
    return CandidateRegistry(data_dir=data_dir, repo_root=ROOT_DIR)


def _milestone_report(candidate_id: str | None = None, *, data_dir: Path | str | None = None) -> dict:
    if candidate_id:
        ctx = resolve_candidate_context(candidate_id, repo_root=ROOT_DIR, data_dir=data_dir)
        csv_path = ctx.csv_path
    else:
        csv_path = ROOT_DIR / "applications.csv"
    rows = load_ledger(csv_path)
    return enrich_operational(summarize(rows))


def _control(action: str, platform: str = "") -> dict:
    """Dashboard controls — fixed, safe actions only (no STOP, no withdrawals)."""
    root = str(ROOT_DIR)
    action = (action or "").strip().lower()
    platform = (platform or "").strip().lower()
    if action == "pause_all":
        (ROOT_DIR / "PAUSE").write_text("paused from dashboard\n", encoding="utf-8")
        return {"ok": True, "message": "PAUSE file set — runners stop at the next attempt boundary."}
    if action == "resume_all":
        try:
            (ROOT_DIR / "PAUSE").unlink()
        except FileNotFoundError as _suppressed_exc:
            record_suppressed("scripts.web.web_server._control", _suppressed_exc)
        return {"ok": True, "message": "PAUSE removed — runners resume on the next tick."}
    if action in ("start_all", "retry_recoverable"):
        subprocess.Popen(
            [sys.executable, "-u", "scripts/ops/routine.py", "--target", "100"],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "message": f"routine started ({action}: tops up every ready platform toward its target)."}
    if action == "start_platform":
        allowed = {"wellfound", "indeed", "ziprecruiter", "mygreenhouse", "ats"}
        if platform not in allowed:
            return {"ok": False, "message": f"platform must be one of {sorted(allowed)}"}
        subprocess.Popen(
            [sys.executable, "-u", "scripts/ops/routine.py", "--target", "100", "--platforms", platform],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "message": f"routine started for {platform}."}
    return {"ok": False, "message": f"unknown action {action!r}"}


def _candidate_action(
    reg: CandidateRegistry,
    candidate_id: str,
    action: str,
) -> dict:
    """Execute a safe per-candidate administrative control operation."""
    act = (action or "").strip().lower()
    if act == "pause":
        rec = reg.pause_candidate(candidate_id)
        return {"ok": True, "message": f"Paused {rec['candidate_id']}.", "candidate": reg.readiness_summary(rec["candidate_id"])}
    if act == "resume":
        rec = reg.resume_candidate(candidate_id)
        return {"ok": True, "message": f"Resumed {rec['candidate_id']}.", "candidate": reg.readiness_summary(rec["candidate_id"])}
    if act == "stop":
        rec = reg.stop_candidate(candidate_id)
        return {"ok": True, "message": f"STOP set for {rec['candidate_id']}.", "candidate": reg.readiness_summary(rec["candidate_id"])}
    if act == "unstop":
        rec = reg.unstop_candidate(candidate_id)
        return {"ok": True, "message": f"STOP cleared for {rec['candidate_id']}.", "candidate": reg.readiness_summary(rec["candidate_id"])}
    if act == "archive":
        rec = reg.archive_candidate(candidate_id)
        return {"ok": True, "message": f"Archived {rec['candidate_id']}.", "candidate": rec}
    if act == "verify_readiness":
        return {"ok": True, "candidate": reg.readiness_summary(candidate_id)}
    if act == "export":
        archive = reg.export_candidate(candidate_id)
        return {"ok": True, "message": f"Exported workspace archive: {archive.name}", "archive_path": str(archive)}
    return {"ok": False, "message": f"unknown candidate action {action!r}"}


def _send_dashboard(handler: "AutoApplyWebHandler") -> None:
    raw = _DASHBOARD_HTML.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


class AutoApplyWebHandler(BaseHTTPRequestHandler):
    """Handle live telemetry JSON endpoints, private candidate admin API, and static web/dist assets."""

    data_dir: Path | str | None = None

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _send_json(self, payload: dict, status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/").split("?")[0] or "index.html"
        target = (DIST_DIR / clean).resolve()
        dist_root = DIST_DIR.resolve()
        if not str(target).startswith(str(dist_root)) or not target.is_file():
            target = dist_root / "index.html"
        if not target.is_file():
            self.send_error(404, "web/dist not built yet. Run: cd web && npm run build")
            return
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        cand_param = (qs.get("candidate") or [""])[0].strip()

        if parsed.path == "/api/candidates":
            reg = _registry(self.data_dir)
            include_archived = (qs.get("all") or [""])[0] == "1"
            summaries = [
                reg.readiness_summary(c["candidate_id"])
                for c in reg.list_candidates(include_archived=include_archived)
            ]
            self._send_json({"ok": True, "candidates": summaries})
            return

        if parsed.path.startswith("/api/candidates/"):
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) == 3:
                try:
                    reg = _registry(self.data_dir)
                    cid = parts[2]
                    self._send_json(
                        {
                            "ok": True,
                            "candidate": reg.get_candidate(cid),
                            "readiness": reg.readiness_summary(cid),
                        }
                    )
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=404)
                return
            if len(parts) == 4 and parts[3] == "report":
                try:
                    reg = _registry(self.data_dir)
                    cid = parts[2]
                    ctx = reg.get_context(cid)
                    metrics = compute_operational_metrics(
                        csv_path=ctx.csv_path,
                        queue_dir=ctx.queues_dir,
                        log_dir=ctx.logs_dir,
                    )
                    self._send_json(
                        {
                            "ok": True,
                            "readiness": reg.readiness_summary(cid),
                            "metrics": metrics,
                        }
                    )
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=404)
                return

        if parsed.path == "/api/overview":
            if cand_param:
                try:
                    ctx = resolve_candidate_context(cand_param, repo_root=ROOT_DIR, data_dir=self.data_dir)
                    self._send_json(build_overview_payload(ctx.workspace_dir))
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=404)
            else:
                self._send_json(build_overview_payload(ROOT_DIR))
            return
        if parsed.path == "/api/applications":
            limit = min(500, max(1, int((qs.get("limit") or ["120"])[0])))
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
            try:
                base_dir = (
                    resolve_candidate_context(cand_param, repo_root=ROOT_DIR, data_dir=self.data_dir).workspace_dir
                    if cand_param
                    else ROOT_DIR
                )
            except (KeyError, ValueError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=404)
                return
            res = query_applications(
                base_dir,
                platform=(qs.get("platform") or [""])[0],
                status=(qs.get("status") or [""])[0],
                day=(qs.get("day") or [""])[0],
                q=(qs.get("q") or [""])[0],
                limit=limit,
                offset=offset,
            )
            self._send_json(res)
            return
        if parsed.path == "/api/health":
            self._send_json({"ok": True, "distExists": DIST_DIR.is_dir()})
            return
        if parsed.path == "/api/milestone":
            try:
                self._send_json(_milestone_report(cand_param or None, data_dir=self.data_dir))
            except (KeyError, ValueError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=404)
            return
        if parsed.path in ("/dashboard", "/dashboard/"):
            _send_dashboard(self)
            return
        self._send_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        body = self._read_json_body()

        if parsed.path == "/api/candidates":
            try:
                reg = _registry(self.data_dir)
                raw_roles = body.get("target_roles") or body.get("roles") or ""
                roles = (
                    [str(r).strip() for r in raw_roles if str(r).strip()]
                    if isinstance(raw_roles, list)
                    else [r.strip() for r in str(raw_roles).split(",") if r.strip()]
                )
                profile = {
                    k: v
                    for k, v in {
                        "country": str(body.get("country") or "").strip(),
                        "city": str(body.get("city") or "").strip(),
                        "yearsOfExperience": str(body.get("years") or body.get("yearsOfExperience") or "").strip(),
                        "targetRoles": roles,
                    }.items()
                    if v
                }
                rec = reg.create_candidate(
                    full_name=str(body.get("full_name") or "").strip(),
                    email=str(body.get("email") or "").strip(),
                    profile=profile,
                    preferences={"target_roles": roles} if roles else {},
                    daily_limit=int(body.get("daily_limit") or 25),
                )
                self._send_json({"ok": True, "candidate": reg.readiness_summary(rec["candidate_id"])}, status=201)
            except (ValueError, TypeError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=400)
            return

        if parsed.path.startswith("/api/candidates/") and parsed.path.endswith("/action"):
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) == 4:
                try:
                    reg = _registry(self.data_dir)
                    res = _candidate_action(reg, parts[2], str(body.get("action") or ""))
                    self._send_json(res, status=200 if res.get("ok") else 400)
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=404)
                return

        if parsed.path != "/api/control":
            self._send_json({"ok": False, "message": "not found"}, status=404)
            return
        result = _control(str(body.get("action") or ""), str(body.get("platform") or ""))
        self._send_json(result, status=200 if result.get("ok") else 400)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run MK AutoApply showcase web server.")
    default_port = int(os.environ["PORT"]) if os.environ.get("PORT", "").isdigit() else 8787
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=default_port, help="Bind port (default: PORT or 8787)")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), AutoApplyWebHandler)
    print(f"MK AutoApply website serving at http://{args.host}:{args.port} (Live API + web/dist)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
