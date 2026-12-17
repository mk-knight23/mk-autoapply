"""Serve the compiled MK AutoApply showcase website and live CSV/telemetry JSON API."""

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

from core.common.errors import record_suppressed
from core.common.milestones import load_ledger, summarize
from scripts.web.build_web_data import build_overview_payload, query_applications
from scripts.ops.milestone import enrich_operational

load_dotenv(ROOT_DIR / ".env")

DIST_DIR = ROOT_DIR / "web" / "dist"

_DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>MK AutoApply — 500 Milestone Dashboard</title>
<style>
 body{font-family:system-ui,-apple-system,sans-serif;margin:24px;background:#0b1020;color:#e8ecf4}
 h1{font-size:20px;margin:0 0 4px} .sub{color:#8fa0bd;margin-bottom:16px;font-size:13px}
 table{border-collapse:collapse;width:100%;font-size:13px;margin-top:12px}
 th,td{padding:7px 9px;border-bottom:1px solid #23304d;text-align:left}
 th{color:#8fa0bd;font-weight:600;background:#111a30}
 .bar{height:8px;background:#1c2947;border-radius:4px;overflow:hidden;min-width:90px}
 .bar>span{display:block;height:100%;background:#4c9aff}
 .ok{color:#5ddc9a}.warn{color:#ffcf5c}.bad{color:#ff7b7b}.mut{color:#8fa0bd}
 button{background:#1d2b4b;color:#e8ecf4;border:1px solid #33456f;border-radius:6px;padding:6px 12px;cursor:pointer;font-size:13px}
 button:hover{background:#27395f} .ctl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
 #msg{color:#ffcf5c;font-size:13px;min-height:18px}
</style></head><body>
<h1>MK AutoApply — 500 / platform milestone dashboard</h1>
<div class="sub">Live from applications.csv + runtime state. Only confirmed (status=submitted) unique jobs count.</div>
<div class="ctl">
 <button onclick="ctl('start_all')">Start all</button>
 <button onclick="ctl('pause_all')">Pause all</button>
 <button onclick="ctl('resume_all')">Resume all</button>
 <button onclick="ctl('retry_recoverable')">Retry recoverable failures</button>
 <span class="mut">PAUSE stops new attempts at the next boundary; STOP is reserved for the user.</span>
</div>
<div id="msg"></div>
<table id="tbl"><thead><tr>
 <th>Platform</th><th>Milestone</th><th>Progress</th><th>Confirmed</th><th>Remaining</th><th>Today</th><th>Week</th>
 <th>Operational</th><th>Duplicates prevented</th><th>Pending / Failed</th><th>Main failure reason</th><th>Blocker</th><th>Last success</th><th></th>
</tr></thead><tbody></tbody></table>
<script>
function cls(s){ if(s==='Target Achieved'||s==='Working')return 'ok'; if(s==='Target Blocked'||s==='Externally Blocked')return 'bad'; return s==='In Progress'||s==='Partially Working'?'warn':'mut'; }
function esc(s){ return String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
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
load(); setInterval(load, 15000);
</script></body></html>"""


def _milestone_report() -> dict:
    rows = load_ledger(ROOT_DIR / "applications.csv")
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


def _send_dashboard(handler: "AutoApplyWebHandler") -> None:
    raw = _DASHBOARD_HTML.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


class AutoApplyWebHandler(BaseHTTPRequestHandler):
    """Handle live telemetry JSON endpoints and static web/dist assets."""

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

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
        if parsed.path == "/api/overview":
            self._send_json(build_overview_payload(ROOT_DIR))
            return
        if parsed.path == "/api/applications":
            qs = parse_qs(parsed.query)
            limit = min(500, max(1, int((qs.get("limit") or ["120"])[0])))
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
            res = query_applications(
                ROOT_DIR,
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
            self._send_json(_milestone_report())
            return
        if parsed.path in ("/dashboard", "/dashboard/"):
            _send_dashboard(self)
            return
        self._send_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/control":
            self._send_json({"ok": False, "message": "not found"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            body = {}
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
