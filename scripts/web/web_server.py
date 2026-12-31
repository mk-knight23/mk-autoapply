"""Serve the compiled MK AutoApply showcase website and Auth-Protected Private Multi-Candidate Console."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import CandidateRegistry, distribute_shared_jobs, ingest_shared_jobs, resolve_candidate_context  # noqa: E402
from core.common.errors import record_suppressed  # noqa: E402
from core.version import __version__  # noqa: E402
from core.common.metrics import compute_operational_metrics  # noqa: E402
from core.common.milestones import load_ledger, summarize  # noqa: E402
from scripts.ops.milestone import enrich_operational  # noqa: E402
from scripts.web.build_web_data import build_overview_payload, query_applications  # noqa: E402

load_dotenv(ROOT_DIR / ".env")

DIST_DIR = ROOT_DIR / "web" / "dist"
_COOKIE_NAME = "mk_admin_session"
_SESSION_TTL_SEC = 8 * 3600
_ACTIVE_SESSIONS: dict[str, tuple[int, str]] = {}
_SESSION_LOCK = threading.Lock()
_STATIC_EXTS = {".js", ".mjs", ".css", ".map", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".json", ".woff", ".woff2", ".mp4"}

_LOGIN_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>MK AutoApply — Private Console Sign In</title>
<style>
 :root{--ivory:#FFFCF5;--pearl:#fff;--ink:#20201E;--ink2:#65635E;--gold:#D4AF37;--goldink:#896519;--line:#E9E1D0;--champ:#F4E7BE}
 *{box-sizing:border-box}
 body{font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;background:radial-gradient(60% 50% at 80% 0%,var(--champ) 0%,rgba(244,231,190,0) 70%),var(--ivory);color:var(--ink);display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:16px}
 .box{max-width:400px;width:100%;background:var(--pearl);border:1px solid var(--line);border-radius:22px;padding:26px;box-shadow:0 30px 60px -34px rgba(74,54,12,.35)}
 .mark{width:38px;height:38px;border-radius:10px;background:linear-gradient(180deg,#F1D77F,#D4AF37);display:grid;place-items:center;font-weight:700;color:#3a2c08;font-size:14px;margin-bottom:12px}
 h1{font-family:Georgia,"Instrument Serif",serif;font-weight:400;font-size:26px;margin:0 0 6px}
 p{font-size:13px;color:var(--ink2);margin:0 0 16px}
 input,button{width:100%;padding:11px 12px;border-radius:10px;font-size:13.5px;margin-bottom:10px;font-family:inherit}
 input{background:var(--ivory);color:var(--ink);border:1px solid #D9CEB4}
 input:focus{outline:none;border-color:var(--goldink);box-shadow:0 0 0 3px rgba(212,175,55,.25)}
 button{background:linear-gradient(180deg,#F1D77F,#D4AF37);color:var(--ink);border:none;font-weight:700;cursor:pointer}
 #err{color:#A33446;font-size:12px;min-height:16px}
 .eyebrow{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--goldink);font-weight:600;margin-bottom:8px}
</style></head><body>
<div class="box">
 <div class="mark">MK</div>
 <div class="eyebrow">Private console</div>
 <h1>Operator sign in</h1>
 <p>Enter your administrator token (MK_ADMIN_TOKEN) to open the private console.</p>
 <form onsubmit="return doLogin(event)">
  <input id="tok" type="password" placeholder="Admin token" required autocomplete="current-password" aria-label="Admin token">
  <button type="submit">Sign In</button>
 </form>
 <div id="err" role="alert"></div>
</div>
<script>
async function doLogin(ev){
  ev.preventDefault();
  const token = document.getElementById('tok').value;
  const r = await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});
  const d = await r.json();
  if(d.ok){ location.href='/dashboard'; } else { document.getElementById('err').textContent = d.message || 'Sign in failed'; }
  return false;
}
</script></body></html>"""

_DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MK AutoApply — Private Multi-Candidate Operations Console</title>
<style>
 *{box-sizing:border-box}
 body{font-family:system-ui,-apple-system,sans-serif;margin:0;padding:16px;background:#060B18;color:#e8ecf4;overflow-x:hidden}
 .wrap{max-width:1280px;margin:0 auto}
 .hdr{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px}
 h1{font-size:19px;margin:0;color:#fbbf24}
 h2{font-size:15px;margin:20px 0 8px;color:#38bdf8}
 .sub{color:#8fa0bd;margin:6px 0 12px;font-size:13px}
 .tbl-wrap{width:100%;overflow-x:auto;border:1px solid #1e2d4a;border-radius:10px;background:#0b1326}
 table{border-collapse:collapse;width:100%;min-width:720px;font-size:12px}
 th,td{padding:8px 10px;border-bottom:1px solid #1e2d4a;text-align:left;vertical-align:top}
 th{color:#8fa0bd;font-weight:600;background:#101a34}
 .bar{height:8px;background:#1c2947;border-radius:4px;overflow:hidden;min-width:80px}
 .bar>span{display:block;height:100%;background:linear-gradient(90deg,#fbbf24,#38bdf8)}
 .ok{color:#5ddc9a}.warn{color:#ffcf5c}.bad{color:#ff7b7b}.mut{color:#8fa0bd}
 button{background:#162544;color:#e8ecf4;border:1px solid #2c4370;border-radius:6px;padding:6px 10px;cursor:pointer;font-size:12px;margin:2px}
 button:hover{background:#213763;border-color:#fbbf24}
 button.danger{border-color:#7f1d1d;color:#fca5a5}
 input,textarea,select{background:#060B18;color:#e8ecf4;border:1px solid #2c4370;border-radius:6px;padding:6px 8px;font-size:12px;max-width:100%}
 .ctl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
 .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-top:12px}
 .card{background:#0b1326;border:1px solid #1e2d4a;border-radius:10px;padding:12px 14px;margin-top:12px}
 #msg{color:#fbbf24;font-size:13px;min-height:18px;margin:8px 0}
 pre{background:#060B18;border:1px solid #1e2d4a;border-radius:8px;padding:10px;overflow-x:auto;font-size:11px;max-height:260px}
</style></head><body><div class="wrap">
<div class="hdr">
 <div>
  <h1>MK AutoApply — Private Multi-Candidate Console</h1>
  <div class="sub">Local private admin API backed by registry.sqlite, candidate workspaces, and append-only ledgers.</div>
 </div>
 <div class="ctl">
  <label><input id="showArch" type="checkbox" onchange="loadCandidates()"> Archived</label>
  <button onclick="ctl('start_all')">Start owner routine</button>
  <button onclick="ctl('pause_all')">Pause all</button>
  <button onclick="ctl('resume_all')">Resume all</button>
  <button onclick="logout()">Sign out</button>
 </div>
</div>
<div id="msg"></div>

<h2>Managed Candidates</h2>
<div class="card">
 <form id="addForm" class="ctl" onsubmit="return addCandidate(event)">
  <input name="full_name" placeholder="Full Name *" required>
  <input name="email" type="email" placeholder="Email">
  <input name="country" placeholder="Country">
  <input name="city" placeholder="City">
  <input name="years" placeholder="Years Exp" style="width:88px">
  <input name="roles" placeholder="Target Roles (comma-separated)">
  <input name="daily_limit" type="number" value="25" min="1" max="500" style="width:78px">
  <button type="submit">+ Add Candidate</button>
 </form>
 <div class="tbl-wrap"><table id="ctbl"><thead><tr>
  <th>ID</th><th>Candidate</th><th>Readiness</th><th>Mode / Auth</th><th>Application activity</th><th>Status</th><th>CDP</th><th>Controls</th>
 </tr></thead><tbody></tbody></table></div>
</div>

<div id="inspector" class="card" style="display:none">
 <h2 id="inspTitle">Candidate Workspace</h2>
 <div class="grid">
  <div>
   <h3>Profile, Preferences &amp; Answers</h3>
   <form id="editForm" onsubmit="return saveEdit(event)">
    <div class="ctl"><input id="edName" placeholder="Full Name"><input id="edCountry" placeholder="Country"><input id="edCity" placeholder="City"></div>
    <div class="ctl"><input id="edYears" placeholder="Years Exp"><input id="edLimit" type="number" placeholder="Daily Limit"><input id="edRoles" placeholder="Target Roles (comma-separated)"></div>
    <div class="ctl"><input id="edExcl" placeholder="Excluded Employers (comma-separated)" style="width:100%"></div>
    <div class="ctl"><textarea id="edAnswers" rows="3" style="width:100%" placeholder='{"Question?":"Answer"}'></textarea></div>
    <button type="submit">Save Profile &amp; Preferences</button>
   </form>
  </div>
  <div>
   <h3>Resume Upload &amp; Parse</h3>
   <form onsubmit="return uploadResumeUI(event)">
    <div class="ctl"><input id="resFile" type="file" accept=".pdf,.docx" required><input id="resVar" value="default" placeholder="Variant" style="width:90px"></div>
    <button type="submit">Upload &amp; Extract Resume</button>
   </form>
   <p>Review these extracted facts against the document before confirming. This does not approve application answers.</p>
   <pre id="resumeReview">No extracted resume.</pre>
   <label><input id="resumeReviewed" type="checkbox"> I reviewed these extracted facts against the resume</label>
   <button type="button" onclick="confirmResumeReview()">Confirm resume review</button>
   <h3>Automation Schedule</h3>
   <form onsubmit="return saveSchedule(event)">
    <div class="ctl">
     <label><input id="scEn" type="checkbox"> Enabled</label>
     <input id="scTz" value="UTC" placeholder="Timezone" style="width:120px">
     <input id="scPlats" value="ats" placeholder="Platforms" style="width:110px">
     <select id="scMode"><option value="dry_run">dry_run</option><option value="live">live</option></select>
    </div>
    <div class="ctl">
     <input id="scStart" type="number" value="9" min="0" max="23" style="width:70px">
     <input id="scEnd" type="number" value="18" min="0" max="23" style="width:70px">
     <input id="scLimit" type="number" value="25" min="1" style="width:75px">
     <button type="submit">Save Schedule</button>
    </div>
   </form>
  </div>
 </div>
 <pre id="inspOutput"></pre>
</div>

<h2>500 / Platform Milestone Scoreboard</h2>
<div class="tbl-wrap"><table id="tbl"><thead><tr>
 <th>Platform</th><th>Milestone</th><th>Progress</th><th>Confirmed</th><th>Remaining</th><th>Today</th><th>Week</th>
 <th>Operational</th><th>Duplicates prevented</th><th>Pending / Failed</th><th>Main failure reason</th><th></th>
</tr></thead><tbody></tbody></table></div>

<script>
let selectedCid = '';
let resumeReviewDigest = '';
function cls(s){ if(s==='Target Achieved'||s==='Working'||s==='active'||s==='live_capable')return 'ok'; if(s==='Target Blocked'||s==='Externally Blocked'||s==='archived')return 'bad'; return s==='In Progress'||s==='Partially Working'||s==='paused'||s==='dry_run_only'?'warn':'mut'; }
function esc(s){ return String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
async function api(url, opts){
  const merged = Object.assign({}, opts || {});
  merged.headers = Object.assign({'X-Requested-With': 'mk-autoapply-admin'}, merged.headers || {});
  const r = await fetch(url, merged);
  if(r.status === 401){ location.href='/login'; throw new Error('auth_required'); }
  return r.json();
}
async function logout(){ await fetch('/api/auth/logout',{method:'POST',headers:{'X-Requested-With':'mk-autoapply-admin'}}); location.href='/login'; }
async function loadCandidates(){
  const arch = document.getElementById('showArch').checked ? '1' : '0';
  const d = await api('/api/candidates?all='+arch);
  const tb = document.querySelector('#ctbl tbody'); tb.innerHTML='';
  if(!d.candidates || !d.candidates.length){
    tb.innerHTML = '<tr><td colspan="8" class="mut">No candidates registered yet — add one above or migrate owner MK-0001.</td></tr>';
    return;
  }
  for(const c of d.candidates){
    const tr = document.createElement('tr');
    const archBtn = c.status === 'archived'
      ? `<button onclick="candAct('${esc(c.candidate_id)}','restore')">Restore</button>`
      : `<button onclick="candAct('${esc(c.candidate_id)}','archive')">Archive</button>`;
    tr.innerHTML = `<td><b>${esc(c.candidate_id)}</b></td><td>${esc(c.full_name)}<br><span class="mut">${esc(c.email)}</span></td>
     <td><div class="bar"><span style="width:${c.readiness_pct}%"></span></div>${c.readiness_pct}% (res:${c.resume_count}, ans:${c.answer_rules_count})</td>
     <td class="${cls(c.execution_mode)}">${esc(c.execution_mode)} · ${esc(c.authorization_status)}</td>
     <td>${c.submitted_count} submitted · ${c.unknown_count} unknown<br>${c.total_events} events</td>
     <td class="${cls(c.status)}">${esc(c.status)}${c.stopped?' (STOP)':''}</td>
     <td>:${c.cdp_port}</td>
     <td>
      <button onclick="openInspector('${esc(c.candidate_id)}')">Manage</button>
      <button onclick="candAct('${esc(c.candidate_id)}','dry_run')">Dry Run</button>
      <button onclick="candAct('${esc(c.candidate_id)}','pause')">Pause</button>
      <button onclick="candAct('${esc(c.candidate_id)}','resume')">Resume</button>
      <button onclick="candAct('${esc(c.candidate_id)}','stop')">Stop</button>
      <button onclick="candAct('${esc(c.candidate_id)}','export')">Export</button>
      ${archBtn}
      <button class="danger" onclick="deleteCand('${esc(c.candidate_id)}')">Delete</button>
     </td>`;
    tb.appendChild(tr);
  }
}
async function openInspector(cid){
  selectedCid = cid;
  const d = await api('/api/candidates/'+encodeURIComponent(cid));
  if(cid !== selectedCid) return;
  document.getElementById('inspector').style.display = 'block';
  document.getElementById('inspTitle').textContent = `Manage ${cid} — ${d.candidate.full_name}`;
  const review = d.profile.lastParsedResume;
  resumeReviewDigest = review?.reviewDigest || '';
  document.getElementById('resumeReview').textContent = review ? JSON.stringify({file: review.file_name, extracted: review.extracted, missing: review.missing_fields, verified: review.verified}, null, 2) : 'No extracted resume.';
  document.getElementById('resumeReviewed').checked = false;
  document.getElementById('edName').value = d.profile.fullName || d.candidate.full_name || '';
  document.getElementById('edCountry').value = d.profile.country || '';
  document.getElementById('edCity').value = d.profile.city || '';
  document.getElementById('edYears').value = d.profile.yearsOfExperience || '';
  document.getElementById('edLimit').value = d.candidate.daily_limit || 25;
  document.getElementById('edRoles').value = (d.preferences.target_roles || d.candidate.target_roles || []).join(', ');
  document.getElementById('edExcl').value = (d.preferences.excluded_employers || []).join(', ');
  document.getElementById('edAnswers').value = JSON.stringify(d.answers || {}, null, 2);
  if(d.schedule){
    document.getElementById('scEn').checked = !!d.schedule.enabled;
    document.getElementById('scTz').value = d.schedule.timezone || 'UTC';
    document.getElementById('scPlats').value = (d.schedule.allowed_platforms || ['ats']).join(',');
    document.getElementById('scMode').value = d.schedule.mode || 'dry_run';
    document.getElementById('scStart').value = d.schedule.start_hour ?? 9;
    document.getElementById('scEnd').value = d.schedule.end_hour ?? 18;
    document.getElementById('scLimit').value = d.schedule.daily_limit ?? 25;
  }
  const rep = await api('/api/candidates/'+encodeURIComponent(cid)+'/report');
  const apps = await api('/api/applications?candidate='+encodeURIComponent(cid)+'&limit=10');
  if(cid !== selectedCid) return;
  document.getElementById('inspOutput').textContent = JSON.stringify({readiness: d.readiness, report: rep.metrics, recentApps: apps.rows || [], evidenceFiles: d.evidenceFiles}, null, 2);
}
async function saveEdit(ev){
  ev.preventDefault();
  if(!selectedCid) return false;
  let answersObj = undefined;
  try { const raw = document.getElementById('edAnswers').value.trim(); if(raw) answersObj = JSON.parse(raw); } catch { document.getElementById('msg').textContent='Invalid Answers JSON'; return false; }
  const roles = document.getElementById('edRoles').value.split(',').map(x=>x.trim()).filter(Boolean);
  const excl = document.getElementById('edExcl').value.split(',').map(x=>x.trim()).filter(Boolean);
  const d = await api('/api/candidates/'+encodeURIComponent(selectedCid), {
    method: 'PUT',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      full_name: document.getElementById('edName').value,
      daily_limit: Number(document.getElementById('edLimit').value || 25),
      profile: {fullName: document.getElementById('edName').value, country: document.getElementById('edCountry').value, city: document.getElementById('edCity').value, yearsOfExperience: document.getElementById('edYears').value, targetRoles: roles},
      preferences: {target_roles: roles, excluded_employers: excl, daily_limit: Number(document.getElementById('edLimit').value || 25)},
      answers: answersObj,
    }),
  });
  document.getElementById('msg').textContent = d.ok ? `Saved ${selectedCid}` : (d.message || 'Save error');
  loadCandidates(); openInspector(selectedCid);
  return false;
}
async function uploadResumeUI(ev){
  ev.preventDefault();
  if(!selectedCid) return false;
  const f = document.getElementById('resFile').files[0];
  if(!f) return false;
  const buf = await f.arrayBuffer();
  let bin = ''; new Uint8Array(buf).forEach(b => bin += String.fromCharCode(b));
  const d = await api('/api/candidates/'+encodeURIComponent(selectedCid)+'/resume', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({filename: f.name, variant: document.getElementById('resVar').value || 'default', content_base64: btoa(bin)}),
  });
  document.getElementById('msg').textContent = d.ok ? `Uploaded ${f.name}` : (d.message || 'Upload error');
  loadCandidates(); openInspector(selectedCid);
  return false;
}
async function confirmResumeReview(){
  if(!selectedCid || !resumeReviewDigest || !document.getElementById('resumeReviewed').checked){
    document.getElementById('msg').textContent = 'Review the extracted facts and select the confirmation checkbox.';
    return;
  }
  const d = await api('/api/candidates/'+encodeURIComponent(selectedCid)+'/resume-review', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({digest: resumeReviewDigest, confirmed: true}),
  });
  document.getElementById('msg').textContent = d.ok ? 'Resume extraction review recorded.' : (d.message || 'Review failed.');
  if(d.ok) await openInspector(selectedCid);
}
async function saveSchedule(ev){
  ev.preventDefault();
  if(!selectedCid) return false;
  const d = await api('/api/candidates/'+encodeURIComponent(selectedCid)+'/schedule', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      enabled: document.getElementById('scEn').checked,
      timezone: document.getElementById('scTz').value,
      allowed_platforms: document.getElementById('scPlats').value.split(',').map(x=>x.trim()).filter(Boolean),
      mode: document.getElementById('scMode').value,
      start_hour: Number(document.getElementById('scStart').value || 9),
      end_hour: Number(document.getElementById('scEnd').value || 18),
      daily_limit: Number(document.getElementById('scLimit').value || 25),
    }),
  });
  document.getElementById('msg').textContent = d.ok ? `Schedule saved for ${selectedCid}` : (d.message || 'Schedule error');
  openInspector(selectedCid);
  return false;
}
async function addCandidate(ev){
  ev.preventDefault();
  const body = Object.fromEntries(new FormData(ev.target).entries());
  const d = await api('/api/candidates',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  document.getElementById('msg').textContent = d.ok ? `Created candidate ${d.candidate.candidate_id}` : (d.message || 'Error');
  if(d.ok) ev.target.reset();
  loadCandidates();
  return false;
}
async function candAct(cid, action){
  const d = await api(`/api/candidates/${encodeURIComponent(cid)}/action`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});
  document.getElementById('msg').textContent = d.message || JSON.stringify(d);
  loadCandidates();
}
async function deleteCand(cid){
  if(!window.confirm(`Permanently delete ${cid} and its workspace?`)) return;
  const d = await api(`/api/candidates/${encodeURIComponent(cid)}?confirm=1`,{method:'DELETE'});
  document.getElementById('msg').textContent = d.ok ? `Deleted ${cid}` : (d.message || 'Delete error');
  if(selectedCid === cid) document.getElementById('inspector').style.display='none';
  loadCandidates();
}
async function load(){
  const d = await api('/api/milestone');
  const tb = document.querySelector('#tbl tbody'); tb.innerHTML='';
  for(const [name,s] of Object.entries(d.platforms)){
    const tr=document.createElement('tr');
    tr.innerHTML = `<td><b>${esc(name)}</b></td><td class="${cls(s.milestone_status)}">${esc(s.milestone_status)}</td>
     <td><div class="bar"><span style="width:${s.pct}%"></span></div>${s.pct}%</td>
     <td>${s.confirmed_total} / ${s.target}</td><td>${s.remaining}</td><td>${s.confirmed_today}</td><td>${s.confirmed_week}</td>
     <td class="${cls(s.operational_status)}">${esc(s.operational_status)}</td><td>${s.duplicates_prevented}</td>
     <td>${s.pending} / ${s.failed}</td><td class="mut">${esc(s.main_failure_reason)}</td>
     <td><button onclick="ctl('start_platform','${esc(name)}')">Start</button></td>`;
    tb.appendChild(tr);
  }
}
async function ctl(action, platform){
  const d = await api('/api/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,platform:platform||''})});
  document.getElementById('msg').textContent = d.message || JSON.stringify(d);
  setTimeout(load, 800);
}
loadCandidates(); load(); setInterval(()=>{loadCandidates(); load();}, 15000);
</script></div></body></html>"""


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
        if (ROOT_DIR / "STOP").exists() or (ROOT_DIR / "PAUSE").exists():
            return {"ok": False, "message": "STOP or PAUSE is active — refusing to start routine."}
        subprocess.Popen(
            [sys.executable, "-u", "scripts/ops/routine.py", "--target", "100"],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "message": f"routine started ({action}: tops up every ready platform toward its target)."}
    if action == "start_platform":
        if (ROOT_DIR / "STOP").exists() or (ROOT_DIR / "PAUSE").exists():
            return {"ok": False, "message": "STOP or PAUSE is active — refusing to start platform."}
        allowed = {"wellfound", "indeed", "ziprecruiter", "simplyhired", "mygreenhouse", "ats"}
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
    *,
    platform: str = "ats",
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
    if act == "restore":
        rec = reg.restore_candidate(candidate_id)
        return {"ok": True, "message": f"Restored {rec['candidate_id']} (paused).", "candidate": reg.readiness_summary(rec["candidate_id"])}
    if act in {"verify_readiness", "verify"}:
        return {"ok": True, "message": "Readiness verified.", "candidate": reg.readiness_summary(candidate_id)}
    if act == "dry_run":
        ctx = reg.get_context(candidate_id)
        try:
            subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(ROOT_DIR / "scripts" / "run.py"),
                "--candidate",
                ctx.candidate_id,
                "--data-dir",
                str(reg.data_dir),
                "--platform",
                platform or "ats",
                "--limit",
                "3",
                "--skip-profile-check",
            ],
            cwd=str(ROOT_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            )
        except OSError:
            return {"ok": False, "message": "Automation launch failed."}
        return {"ok": True, "message": f"Dry-run process launched for {ctx.candidate_id}; outcome unverified."}
    if act == "start_authorized":
        ctx = reg.get_context(candidate_id)
        ok_live, reason_live = ctx.can_submit(send=True)
        if not ok_live:
            return {"ok": False, "message": f"Live apply blocked: {reason_live}"}
        try:
            subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(ROOT_DIR / "scripts" / "run.py"),
                "--candidate",
                ctx.candidate_id,
                "--data-dir",
                str(reg.data_dir),
                "--platform",
                platform or "ats",
                "--limit",
                "3",
                "--send",
            ],
            cwd=str(ROOT_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            )
        except OSError:
            return {"ok": False, "message": "Automation launch failed."}
        return {"ok": True, "message": f"Authorized process launched for {ctx.candidate_id}; outcome unverified."}
    if act == "export":
        archive = reg.export_candidate(candidate_id)
        return {"ok": True, "message": f"Exported workspace archive: {archive.name}", "archive_path": str(archive)}
    return {"ok": False, "message": f"unknown candidate action {action!r}"}


class AutoApplyWebHandler(BaseHTTPRequestHandler):
    """Handle showcase static files + auth-protected private Multi-Candidate Admin API."""

    data_dir: Path | str | None = None
    admin_token: str | None = None

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _effective_admin_token(self) -> str:
        tok = (self.admin_token or os.environ.get("MK_ADMIN_TOKEN") or "").strip()
        if tok:
            return tok
        reg_dir = Path(self.data_dir) if self.data_dir else (ROOT_DIR.parent / "mk-autoapply-data")
        tok_file = reg_dir / ".admin_token"
        if tok_file.is_file():
            return tok_file.read_text(encoding="utf-8").strip()
        return ""

    def _is_authenticated(self) -> bool:
        secret = self._effective_admin_token()
        if not secret:
            return False  # Fail closed when unconfigured
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            if hmac.compare_digest(auth_hdr[7:].strip(), secret):
                return True
        x_tok = (self.headers.get("X-Admin-Token") or "").strip()
        if x_tok and hmac.compare_digest(x_tok, secret):
            return True
        raw_cookie = self.headers.get("Cookie") or ""
        if raw_cookie:
            cookie: SimpleCookie = SimpleCookie()
            try:
                cookie.load(raw_cookie)
                if _COOKIE_NAME in cookie:
                    session = cookie[_COOKIE_NAME].value
                    with _SESSION_LOCK:
                        record = _ACTIVE_SESSIONS.get(session)
                    if record and record[0] >= time.time() and hmac.compare_digest(record[1], hashlib.sha256(secret.encode()).hexdigest()):
                        return True
            except Exception:
                pass
        return False

    def _require_auth(self, *, html_redirect: bool = False, check_csrf: bool = False) -> bool:
        if not self._is_authenticated():
            if html_redirect:
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()
            else:
                self._send_json({"ok": False, "message": "admin_auth_required"}, status=401)
            return False
        if check_csrf:
            auth_hdr = (self.headers.get("Authorization") or "").strip()
            x_tok = (self.headers.get("X-Admin-Token") or "").strip()
            if not auth_hdr and not x_tok and self.headers.get("X-Requested-With") != "mk-autoapply-admin":
                self._send_json({"ok": False, "message": "csrf_header_required"}, status=403)
                return False
        return True

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _send_json(self, payload: dict, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html: str, status: int = 200) -> None:
        raw = html.replace("</h1>", f" <small>v{__version__}</small></h1>", 1).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_static(self, rel_path: str) -> None:
        clean = rel_path.split("?", 1)[0]
        if clean.startswith("/mk-autoapply/"):
            clean = clean[len("/mk-autoapply/"):]
        clean = clean.lstrip("/") or "index.html"
        dist_root = DIST_DIR.resolve()
        target = (dist_root / clean).resolve()
        if not target.is_relative_to(dist_root):
            self.send_error(403, "Forbidden")
            return
        if not target.is_file():
            # Never return index.html (text/html) for missing static assets (.js/.css/etc.).
            if Path(clean).suffix.lower() in _STATIC_EXTS:
                self.send_error(404, f"Asset not found: {clean}")
                return
            target = dist_root / "index.html"
        if not target.is_file():
            self.send_error(404, "web/dist not built yet. Run: cd web && npm run build")
            return
        mime, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js" or target.suffix == ".mjs":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            mime = "text/css; charset=utf-8"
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

        if parsed.path == "/api/health":
            self._send_json({"ok": True, "distExists": DIST_DIR.is_dir(), "authConfigured": bool(self._effective_admin_token())})
            return
        if parsed.path in ("/login", "/login/"):
            self._send_html(_LOGIN_HTML)
            return
        if parsed.path == "/api/auth/status":
            self._send_json({"authenticated": self._is_authenticated(), "configured": bool(self._effective_admin_token())})
            return

        # All private management routes enforce authentication
        if parsed.path in ("/dashboard", "/dashboard/"):
            if not self._require_auth(html_redirect=True):
                return
            self._send_html(_DASHBOARD_HTML)
            return

        if parsed.path in ("/roster", "/roster/"):
            if not self._require_auth(html_redirect=True):
                return
            self._send_html(_ROSTER_HTML)
            return

        _is_private_api = (
            parsed.path.startswith("/api/candidates")
            or parsed.path.startswith("/api/shared-jobs")
            or parsed.path == "/api/browser/routes"
            or parsed.path in {"/api/control", "/api/milestone", "/api/overview", "/api/applications", "/api/roster"}
            or bool(cand_param)
        )
        if parsed.path.startswith("/api/") and _is_private_api:
            if not self._require_auth(html_redirect=False):
                return

        if parsed.path == "/api/shared-jobs":
            reg = _registry(self.data_dir)
            plat = (qs.get("platform") or [""])[0]
            include_expired = (qs.get("expired") or [""])[0] == "1"
            self._send_json({"ok": True, "jobs": reg.list_shared_jobs(source_platform=plat, include_expired=include_expired, limit=200)})
            return

        if parsed.path == "/api/roster":
            try:
                from scripts.ops.pilot_roster import build_roster

                roster = build_roster(self.data_dir)
            except Exception as exc:  # pragma: no cover - defensive
                self._send_json({"ok": False, "message": f"roster_unavailable:{type(exc).__name__}"}, status=500)
                return
            self._send_json({"ok": True, **roster})
            return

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
                    ctx = reg.get_context(cid)
                    ev_files = sorted(p.name for p in ctx.evidence_dir.glob("*") if p.is_file()) if ctx.evidence_dir.is_dir() else []
                    self._send_json(
                        {
                            "ok": True,
                            "candidate": reg.get_candidate(cid),
                            "readiness": reg.readiness_summary(cid),
                            "profile": ctx.load_profile(),
                            "preferences": ctx.load_preferences(),
                            "answers": ctx.load_answers(),
                            "schedule": reg.get_schedule(cid),
                            "evidenceFiles": ev_files[:50],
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
                    metrics = compute_operational_metrics(csv_path=ctx.csv_path, queue_dir=ctx.queues_dir, log_dir=ctx.logs_dir)
                    self._send_json({"ok": True, "readiness": reg.readiness_summary(cid), "metrics": metrics})
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=404)
                return

        if parsed.path == "/api/overview":
            if cand_param:
                try:
                    ctx = resolve_candidate_context(cand_param, repo_root=ROOT_DIR, data_dir=self.data_dir)
                    self._send_json({**build_overview_payload(ctx.workspace_dir), "version": __version__})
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
        if parsed.path == "/api/browser/routes":
            try:
                from core.automation import browser_config as bc
                from core.automation.capabilities import TASK_DISCOVER, TASK_PREPARE, TASK_SUBMIT
                from core.automation.router import AutomationRouter

                cfg = bc.load_browser_config(ROOT_DIR)
                router = AutomationRouter(config_root=ROOT_DIR)
                rows = []
                for workflow, task_kind in (
                    (bc.WORKFLOW_DISCOVERY, TASK_DISCOVER),
                    (bc.WORKFLOW_FORM_INSPECTION, TASK_PREPARE),
                    (bc.WORKFLOW_APPLICATION_PREP, TASK_PREPARE),
                    (bc.WORKFLOW_SUBMISSION, TASK_SUBMIT),
                ):
                    d = router.route(task_kind, {"workflow": workflow, "candidate_id": cand_param or "MK-0001",
                                                 "live_submission_allowed": False})
                    rows.append({"workflow": workflow, "engine": d.engine, "mode": d.mode,
                                 "missingCapability": d.missing_capability,
                                 "recommendedAction": d.recommended_action, "reason": d.reason[:300]})
                self._send_json({"ok": True, "mode": cfg.get("mode"), "routes": rows})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "message": f"{type(exc).__name__}: {exc}"[:200]}, status=500)
            return

        if parsed.path == "/api/milestone":
            try:
                self._send_json(_milestone_report(cand_param or None, data_dir=self.data_dir))
            except (KeyError, ValueError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=404)
            return

        self._send_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        body = self._read_json_body()

        if parsed.path == "/api/auth/login":
            secret = self._effective_admin_token()
            if not secret:
                self._send_json({"ok": False, "message": "MK_ADMIN_TOKEN is not configured."}, status=503)
                return
            supplied = str(body.get("token") or "").strip()
            if not supplied or not hmac.compare_digest(supplied, secret):
                self._send_json({"ok": False, "message": "Invalid administrator token."}, status=401)
                return
            exp = int(time.time()) + _SESSION_TTL_SEC
            sig = secrets.token_urlsafe(32)
            with _SESSION_LOCK:
                for expired in [key for key, record in _ACTIVE_SESSIONS.items() if record[0] < time.time()]:
                    del _ACTIVE_SESSIONS[expired]
                _ACTIVE_SESSIONS[sig] = (exp, hashlib.sha256(secret.encode()).hexdigest())
            self._send_json(
                {"ok": True, "expiresAt": exp},
                status=200,
                extra_headers={"Set-Cookie": f"{_COOKIE_NAME}={sig}; Path=/; HttpOnly; SameSite=Strict; Max-Age={_SESSION_TTL_SEC}"},
            )
            return

        if parsed.path == "/api/auth/logout":
            cookie: SimpleCookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie") or "")
                if _COOKIE_NAME in cookie:
                    with _SESSION_LOCK:
                        _ACTIVE_SESSIONS.pop(cookie[_COOKIE_NAME].value, None)
            except Exception:
                pass
            self._send_json(
                {"ok": True},
                status=200,
                extra_headers={"Set-Cookie": f"{_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"},
            )
            return

        if not self._require_auth(html_redirect=False, check_csrf=True):
            return

        if parsed.path == "/api/shared-jobs/ingest":
            reg = _registry(self.data_dir)
            raw_jobs = body.get("jobs") if isinstance(body, dict) else None
            if not isinstance(raw_jobs, list):
                self._send_json({"ok": False, "message": "jobs array is required"}, status=400)
                return
            self._send_json({"ok": True, **ingest_shared_jobs(reg, raw_jobs)})
            return

        if parsed.path == "/api/shared-jobs/distribute":
            reg = _registry(self.data_dir)
            cids = body.get("candidate_ids") if isinstance(body, dict) and isinstance(body.get("candidate_ids"), list) else None
            self._send_json({"ok": True, "distribution": distribute_shared_jobs(reg, candidate_ids=cids)})
            return

        # ---- browser operating mode / engine management controls (private, auth + CSRF) ----
        if parsed.path.startswith("/api/browser/"):
            from core.automation import browser_config as bc

            action = parsed.path[len("/api/browser/"):]
            try:
                if action == "mode":
                    cfg = bc.set_mode(str((body or {}).get("mode") or ""), ROOT_DIR)
                    self._send_json({"ok": True, "mode": cfg["mode"]})
                    return
                if action == "engine":
                    engine = str((body or {}).get("engine") or "").strip().lower()
                    cfg = bc.set_engine_enabled(engine, bool((body or {}).get("enabled")), ROOT_DIR)
                    self._send_json({"ok": True, "engine": engine,
                                     "enabled": cfg["engines"][engine]["enabled"]})
                    return
                if action == "family":
                    cfg = bc.set_family_restriction(
                        allow_google_chrome=(body or {}).get("allow_google_chrome"),
                        allow_chromium_family=(body or {}).get("allow_chromium_family"),
                        root=ROOT_DIR,
                    )
                    self._send_json({"ok": True, "allowGoogleChrome": cfg["allow_google_chrome"],
                                     "allowChromiumFamily": cfg["allow_chromium_family"]})
                    return
                if action == "prefer":
                    engines = (body or {}).get("engines") or []
                    if isinstance(engines, str):
                        engines = [e.strip() for e in engines.split(",") if e.strip()]
                    cfg = bc.set_preference(str((body or {}).get("workflow") or ""), list(engines), ROOT_DIR)
                    self._send_json({"ok": True, "preferences": cfg.get("preferences") or {}})
                    return
                if action == "restore":
                    cfg = bc.restore_previous(ROOT_DIR)
                    self._send_json({"ok": True, "mode": cfg["mode"],
                                     "remainingSnapshots": len(cfg.get("previous") or [])})
                    return
                if action == "cleanup":
                    from core.orchestration.engine_hygiene import cleanup_engines

                    apply = bool((body or {}).get("apply"))
                    self._send_json({"ok": True, "apply": apply, **cleanup_engines(apply=apply)})
                    return
            except ValueError as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=400)
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "message": f"{type(exc).__name__}: {exc}"[:200]}, status=500)
                return
            self._send_json({"ok": False, "message": "unknown browser action"}, status=404)
            return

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

        if parsed.path.startswith("/api/candidates/"):
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) == 4 and parts[3] == "action":
                try:
                    reg = _registry(self.data_dir)
                    res = _candidate_action(reg, parts[2], str(body.get("action") or ""), platform=str(body.get("platform") or "ats"))
                    self._send_json(res, status=200 if res.get("ok") else 400)
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=404)
                return
            if len(parts) == 4 and parts[3] == "resume":
                try:
                    reg = _registry(self.data_dir)
                    raw_b64 = str(body.get("content_base64") or "").strip()
                    raw_bytes = base64.b64decode(raw_b64, validate=True)
                    res = reg.upload_resume_bytes(
                        parts[2],
                        str(body.get("filename") or "resume.pdf"),
                        raw_bytes,
                        variant=str(body.get("variant") or "default"),
                    )
                    self._send_json({"ok": True, "candidate_id": parts[2], **res})
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=400)
                return
            if len(parts) == 4 and parts[3] == "resume-review":
                try:
                    reg = _registry(self.data_dir)
                    review = reg.review_resume_extraction(
                        parts[2],
                        expected_digest=str(body.get("digest") or ""),
                        confirmed=body.get("confirmed") is True,
                    )
                    self._send_json({"ok": True, "review": review})
                except (KeyError, ValueError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=400)
                return
            if len(parts) == 4 and parts[3] == "schedule":
                try:
                    reg = _registry(self.data_dir)
                    sched = reg.upsert_schedule(
                        parts[2],
                        enabled=bool(body.get("enabled", True)),
                        allowed_platforms=list(body.get("allowed_platforms") or ["ats"]),
                        start_hour=int(body.get("start_hour", 9)),
                        end_hour=int(body.get("end_hour", 18)),
                        timezone_name=str(body.get("timezone") or "UTC"),
                        daily_limit=int(body.get("daily_limit", 25)),
                        mode=str(body.get("mode") or "dry_run"),
                    )
                    self._send_json({"ok": True, "schedule": sched})
                except (KeyError, ValueError, TypeError) as exc:
                    self._send_json({"ok": False, "message": str(exc)}, status=400)
                return

        if parsed.path != "/api/control":
            self._send_json({"ok": False, "message": "not found"}, status=404)
            return
        result = _control(str(body.get("action") or ""), str(body.get("platform") or ""))
        self._send_json(result, status=200 if result.get("ok") else 400)

    def do_PUT(self) -> None:  # noqa: N802
        if not self._require_auth(html_redirect=False, check_csrf=True):
            return
        parsed = urlparse(self.path)
        body = self._read_json_body()
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "candidates":
            try:
                reg = _registry(self.data_dir)
                updated = reg.update_candidate(
                    parts[2],
                    full_name=body.get("full_name"),
                    email=body.get("email"),
                    profile=body.get("profile") if isinstance(body.get("profile"), dict) else None,
                    preferences=body.get("preferences") if isinstance(body.get("preferences"), dict) else None,
                    answers=body.get("answers") if isinstance(body.get("answers"), dict) else None,
                    daily_limit=int(body["daily_limit"]) if body.get("daily_limit") is not None else None,
                )
                self._send_json({"ok": True, "candidate": reg.readiness_summary(updated["candidate_id"])})
            except (KeyError, ValueError, TypeError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=400)
            return
        self._send_json({"ok": False, "message": "not found"}, status=404)

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._require_auth(html_redirect=False, check_csrf=True):
            return
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "candidates":
            if (qs.get("confirm") or [""])[0] != "1":
                self._send_json({"ok": False, "message": "confirm=1 required to delete candidate"}, status=400)
                return
            try:
                reg = _registry(self.data_dir)
                reg.delete_candidate(parts[2], confirm=True)
                self._send_json({"ok": True, "deleted": parts[2]})
            except (KeyError, ValueError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, status=404)
            return
        self._send_json({"ok": False, "message": "not found"}, status=404)


_ROSTER_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>Pilot roster — MK AutoApply private console</title>
<style>
  :root { --ivory:#FFFCF5; --pearl:#fff; --ink:#20201E; --ink2:#65635E; --gold:#D4AF37; --goldink:#896519; --line:#E9E1D0; --champ:#F4E7BE; --champ-soft:#FBF3DA; --ok:#167653; --okbg:#E7F4EE; --warn:#93620B; --warnbg:#FBF1DC; --err:#A33446; --errbg:#FBEBEE; --info:#2E5A88; --infobg:#EAF1F9; --mute:#857F72; }
  * { box-sizing: border-box; }
  body { margin:0; background: var(--ivory); color: var(--ink); font: 14px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
  a { color: var(--goldink); }
  .wrap { width: min(1240px, 95%); margin: 0 auto; padding: 22px 0 70px; }
  header.top { display:flex; justify-content:space-between; align-items:center; gap:16px; flex-wrap:wrap; padding-bottom:14px; border-bottom:1px solid var(--line); }
  .brand { display:flex; gap:10px; align-items:center; }
  .brand .mark { width:34px; height:34px; border-radius:9px; background:linear-gradient(180deg,#F1D77F,#D4AF37); display:grid; place-items:center; font-weight:700; color:#3a2c08; font-size:13px; }
  .brand b { font-family: Georgia, "Instrument Serif", serif; font-weight:400; font-size:20px; }
  .eyebrow { font-size:11px; letter-spacing:.16em; text-transform:uppercase; color: var(--goldink); font-weight:600; }
  h1 { font-family: Georgia, "Instrument Serif", serif; font-weight:400; font-size:34px; margin:22px 0 4px; letter-spacing:-.01em; }
  .sub { color: var(--ink2); margin:0 0 18px; }
  .kpis { display:grid; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); gap:12px; margin:14px 0 22px; }
  .kpi { background:var(--pearl); border:1px solid var(--line); border-radius:14px; padding:12px 14px; }
  .kpi b { display:block; font-family: Georgia, "Instrument Serif", serif; font-weight:400; font-size:28px; }
  .kpi span { font-size:11px; color:var(--ink2); text-transform:uppercase; letter-spacing:.08em; }
  .card { background:var(--pearl); border:1px solid var(--line); border-radius:18px; padding:18px 20px; margin-bottom:16px; }
  .card h2 { font-family: Georgia, "Instrument Serif", serif; font-weight:400; font-size:24px; margin:0; }
  .row { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  .spread { justify-content:space-between; }
  .ref { font-family: ui-monospace, Menlo, monospace; font-size:12px; background:var(--champ-soft); border:1px solid var(--line); border-radius:6px; padding:1px 7px; }
  .badge { display:inline-flex; align-items:center; gap:5px; padding:2px 9px; border-radius:99px; font-size:11.5px; font-weight:600; border:1px solid transparent; white-space:nowrap; }
  .badge::before { content:''; width:6px; height:6px; border-radius:50%; background:currentColor; }
  .b-ok { background:var(--okbg); color:var(--ok); } .b-warn { background:var(--warnbg); color:var(--warn); }
  .b-err { background:var(--errbg); color:var(--err); } .b-info { background:var(--infobg); color:var(--info); } .b-mute { background:#F2EDE1; color:var(--ink2); }
  .meta { display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px 18px; margin-top:14px; }
  .meta dt { font-size:11px; text-transform:uppercase; letter-spacing:.07em; color:var(--ink2); }
  .meta dd { margin:2px 0 0; overflow-wrap:anywhere; }
  .bar { height:8px; border-radius:99px; background:#F2EDE1; overflow:hidden; margin-top:5px; max-width:220px; }
  .bar > i { display:block; height:100%; background:linear-gradient(90deg,#E3C766,#D4AF37); }
  table { width:100%; border-collapse:collapse; margin-top:10px; font-size:12.5px; }
  th { text-align:left; font-size:10.5px; text-transform:uppercase; letter-spacing:.08em; color:var(--ink2); padding:6px 8px; border-bottom:1px solid var(--line); }
  td { padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; overflow-wrap:anywhere; }
  details { margin-top:12px; }
  summary { cursor:pointer; color:var(--goldink); font-weight:600; font-size:12.5px; }
  ul.q { margin:8px 0 0 18px; padding:0; color:var(--ink2); font-size:12.5px; }
  ul.q li { margin-bottom:4px; }
  .grid2 { display:grid; grid-template-columns:repeat(auto-fit, minmax(300px, 1fr)); gap:16px; }
  .note { font-size:12px; color:var(--ink2); }
  footer { margin-top:26px; font-size:11.5px; color:var(--ink2); border-top:1px solid var(--line); padding-top:12px; }
  .sym { font-family: ui-monospace, Menlo, monospace; font-size:11.5px; color:var(--ink2); }
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div class="brand"><span class="mark">MK</span><b>MK AutoApply · Pilot roster</b></div>
    <div class="row">
      <span class="badge b-mute">Private operator view</span>
      <a href="/dashboard">Main console</a>
      <a href="/">Showcase</a>
    </div>
  </header>

  <h1>Candidate pilot roster</h1>
  <p class="sub">Read-only aggregation from the candidate registry, the owner workspace and the pilot routing/outcome files. No campaign is activated from this page.</p>

  <div class="kpis" id="kpis"></div>
  <div id="cards"><p class="note">Loading roster…</p></div>
  <footer>
    Private console — authenticated with the admin session cookie. Data is served from <span class="sym">/api/roster</span> and is never exposed publicly.
    Missing-information lists are questions for the candidate; the answer bank is only extended after candidate confirmation.
  </footer>
</div>
<script>
const BADGE = { 'existing-verified':'b-ok', 'authentication-required':'b-warn', 'candidate-confirmation-required':'b-warn',
  'missing':'b-err', 'not-required':'b-mute', 'unsupported':'b-mute' };
function esc(s){ return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function badge(text, cls){ return `<span class="badge ${cls||'b-mute'}">${esc(text)}</span>`; }
function authTone(status){ const s=String(status||'').toLowerCase(); if (s==='approved') return 'b-ok'; if (s.startsWith('partial')) return 'b-warn'; if (s==='pending') return 'b-warn'; return 'b-mute'; }
function num(v){ return (v===null || v===undefined || v==='') ? '—' : (typeof v==='boolean' ? (v ? 'yes' : 'no') : String(v)); }

async function load(){
  const res = await fetch('/api/roster', { credentials:'same-origin', headers:{ 'Accept':'application/json' } });
  if (!res.ok) { document.getElementById('cards').innerHTML = '<div class="card">Could not load roster (HTTP '+res.status+').</div>'; return; }
  const d = await res.json();
  const cs = d.candidates || [];
  const ready = cs.filter(c => c.authorization && String(c.authorization.status||'').toLowerCase()==='approved').length;
  const drafts = cs.filter(c => c.draft).length;
  const withEmail = cs.filter(c => c.email_route && c.email_route.address).length;
  const totalApps = cs.reduce((n,c)=> n + ((c.applications||{}).submitted||0), 0);
  document.getElementById('kpis').innerHTML = [
    [cs.length, 'Candidates'], [ready, 'Authorized'], [drafts, 'Drafts'], [withEmail, 'Confirmed email routes'], [totalApps.toLocaleString(), 'Confirmed applications (all time)']
  ].map(([v,l]) => `<div class="kpi"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join('');

  document.getElementById('cards').innerHTML = cs.map(c => {
    const comp = c.completeness || {};
    const route = c.email_route || {};
    const routeTxt = route.address ? esc(route.address) : '<span class="badge b-warn">no candidate email</span>';
    const proposed = route.proposed ? `<div class="note">proposed (inactive, operator-owned): <span class="sym">${esc(route.proposed)}</span></div>` : '';
    const inv = (c.portal_inventory || {}).platforms || {};
    const invRows = Object.entries(inv).map(([p, v]) => `<tr><td>${esc(p)}</td><td>${badge(v.status, BADGE[v.status]||'b-mute')}</td><td>${esc(v.evidence)}</td></tr>`).join('');
    const other = Object.entries((c.portal_inventory||{}).other_platforms_with_history || {}).map(([p,v]) => `<tr><td>${esc(p)}</td><td>${badge(v.status,'b-ok')}</td><td>${esc(v.evidence)}</td></tr>`).join('');
    const qs = (c.pending_questions || []).map(q => `<li>${esc(typeof q === 'string' ? q : q.question)}</li>`).join('');
    const outcomes = c.outcomes || {};
    const sched = c.schedule ? `${c.schedule.enabled ? 'enabled' : 'disabled'} · ${c.schedule.mode} · cap ${c.schedule.daily_limit}/day` : '—';
    const authStatus = (c.authorization||{}).status || '—';
    return `<section class="card">
      <div class="row spread">
        <div class="row"><h2>${esc(c.full_name)}</h2><span class="ref">${esc(c.candidate_id)}</span>${c.draft ? badge('DRAFT', 'b-warn') : ''}${c.is_owner ? badge('owner', 'b-info') : ''}</div>
        <div class="row">${c.stopped ? badge('STOP file present', 'b-err') : ''}${badge('auth: ' + authStatus, authTone(authStatus))}${c.authorization && c.authorization.live_apply_allowed ? badge('live allowed', 'b-ok') : badge('dry-run only', 'b-mute')}</div>
      </div>
      <div class="note">${esc(c.role_family || '')} · workspace <span class="sym">${esc(c.workspace)}</span> · CDP ${esc(c.cdp_port)}</div>
      <div class="note" style="margin-top:6px"><b>Next:</b> ${esc(c.next_action || '—')}</div>
      <dl class="meta">
        <div><dt>Email route</dt><dd>${routeTxt} ${route.address ? badge(route.ownership || 'unverified', route.active ? 'b-ok' : 'b-info') : ''}${proposed}</dd></div>
        <div><dt>Profile completeness</dt><dd><b>${esc(comp.percent ?? '—')}%</b> (${esc(comp.passed ?? '—')}/${esc(comp.total ?? '—')})<div class="bar"><i style="width:${Math.max(0, Math.min(100, comp.percent||0))}%"></i></div></dd></div>
        <div><dt>Resume</dt><dd>${c.resume && c.resume.status === 'present' ? badge(c.resume.count + ' file(s)', 'b-ok') : badge('missing', 'b-err')}</dd></div>
        <div><dt>Applications</dt><dd>${esc(((c.applications||{}).submitted) ?? 0)} submitted · ${esc(((c.applications||{}).events) ?? 0)} events</dd></div>
        <div><dt>Today / inbox</dt><dd>${esc(c.applications_today ?? 0)} submitted today · pending answers ${esc(c.pending_answers ?? 0)}</dd></div>
        <div><dt>Gmail / browser</dt><dd>${c.browser && c.browser.gmail ? badge('gmail: ' + (c.browser.gmail.status||'unknown'), c.browser.gmail.status==='signed_in'?'b-ok':'b-warn') : badge('not checked','b-mute')}${c.browser && c.browser.port ? ' <span class="sym">CDP '+esc(c.browser.port)+'</span>' : ''}${c.browser && c.browser.linkedin ? ' ' + badge('linkedin: ' + (c.browser.linkedin.status||'?'), c.browser.linkedin.status==='signed_in'?'b-ok':'b-mute') : ''}${c.browser && c.browser.indeed ? ' ' + badge('indeed: ' + (c.browser.indeed.status||'?'), c.browser.indeed.status==='signed_in'?'b-ok':'b-mute') : ''}</dd></div>
        <div><dt>Schedule</dt><dd>${esc(sched)}</dd></div>
        <div><dt>Outcomes</dt><dd class="note">responses ${esc(num(outcomes.recruiter_responses))} · interviews ${esc(num(outcomes.interviews_scheduled))} · offers ${esc(num(outcomes.offers_received))} · joining ${esc(num(outcomes.joining_completed))}</dd></div>
      </dl>
      <details><summary>Missing information (${(c.pending_questions||[]).length} questions)</summary><ul class="q">${qs || '<li>None</li>'}</ul></details>
      <details><summary>Portal inventory</summary>
        <table><thead><tr><th>Platform</th><th>Status</th><th>Evidence</th></tr></thead><tbody>${invRows}${other}</tbody></table>
      </details>
      <details><summary>Completeness checks</summary>
        <table><thead><tr><th>Check</th><th>Status</th></tr></thead><tbody>${Object.entries(comp.checks||{}).map(([k,v])=>`<tr><td>${esc(k.replace(/_/g,' '))}</td><td>${v?badge('yes','b-ok'):badge('missing','b-err')}</td></tr>`).join('')}</tbody></table>
      </details>
    </section>`;
  }).join('');
}
load().catch(e => { document.getElementById('cards').innerHTML = '<div class="card">Error loading roster: '+esc(e)+'</div>'; });
</script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Run MK AutoApply showcase web server and private admin console.")
    default_port = int(os.environ["PORT"]) if os.environ.get("PORT", "").isdigit() else 8787
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=default_port, help="Bind port (default: PORT or 8787)")
    parser.add_argument("--generate-token", action="store_true", help="Print a fresh random MK_ADMIN_TOKEN and exit.")
    args = parser.parse_args()
    if args.generate_token:
        print(secrets.token_urlsafe(32))
        return 0

    server = ThreadingHTTPServer((args.host, args.port), AutoApplyWebHandler)
    print(f"MK AutoApply website serving at http://{args.host}:{args.port} (Live API + Private Admin /dashboard)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
