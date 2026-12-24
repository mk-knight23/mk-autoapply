import { useState } from 'react'
import { Power, RotateCcw, ShieldAlert, SlidersHorizontal } from 'lucide-react'

const SEVERITY = {
  high: 'border-rose-400/40 bg-rose-400/10 text-rose-200',
  medium: 'border-amber-400/40 bg-amber-400/10 text-amber-200',
  info: 'border-slate-700 bg-slate-900 text-slate-300',
}

const OP_LABELS = [
  ['discovery', 'Discovery'],
  ['rendering', 'Rendering'],
  ['form_inspection', 'Inspect'],
  ['application_preparation', 'Prepare'],
  ['authenticated_workflow', 'Auth'],
  ['final_submission', 'Submit'],
]

async function postBrowser(action, payload) {
  const res = await fetch(`/api/browser/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'mk-autoapply-admin' },
    body: JSON.stringify(payload || {}),
  })
  return res.json().catch(() => ({ ok: false, message: `HTTP ${res.status}` }))
}

function fmt(value, suffix = '') {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return `${Number.isInteger(value) ? value : value.toFixed(1)}${suffix}`
  return `${value}${suffix}`
}

export default function EngineManagementSection({ management, independence, resourceHistory, onRefresh }) {
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState('')
  const mgmt = management || {}
  const engines = mgmt.engines || []
  const modes = mgmt.modes || []
  const alerts = mgmt.alerts || []
  const indep = independence || {}
  const pct = indep.percentages || {}
  const history = (resourceHistory && resourceHistory.available ? resourceHistory.rows : []).slice(-120)

  const run = async (label, action, payload) => {
    setBusy(label)
    setNote('')
    try {
      const out = await postBrowser(action, payload)
      setNote(out.ok ? `${label}: ok` : `${label}: ${out.message || 'failed'}`)
      if (out.ok && onRefresh) onRefresh()
    } catch (err) {
      setNote(`${label}: ${err?.message || 'network error'}`)
    } finally {
      setBusy('')
    }
  }

  return (
    <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-amber-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">Engine management</h3>
        </div>
        <button
          type="button"
          disabled={Boolean(busy) || !(mgmt.previousSnapshots > 0)}
          onClick={() => run('restore', 'restore', {})}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 py-1 font-mono text-[11px] text-slate-300 disabled:opacity-40"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> Restore previous
        </button>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <label className="font-mono text-[11px] uppercase tracking-wider text-slate-500" htmlFor="browser-mode">
          Operating mode
        </label>
        <select
          id="browser-mode"
          value={mgmt.mode || 'auto'}
          onChange={(e) => run('mode', 'mode', { mode: e.target.value })}
          className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-sm text-slate-100"
        >
          {modes.map((m) => (
            <option key={m.mode} value={m.mode}>
              {m.mode}
            </option>
          ))}
        </select>
        <span className="font-mono text-[11px] text-slate-500">
          {modes.find((m) => m.mode === mgmt.mode)?.description || ''}
        </span>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-400">
        <span>Google Chrome allowed: {String(Boolean(mgmt.allowGoogleChrome))}</span>
        <button
          type="button"
          className="rounded border border-slate-700 px-2 py-0.5"
          onClick={() => run('chrome', 'family', { allow_google_chrome: !mgmt.allowGoogleChrome })}
        >
          {mgmt.allowGoogleChrome ? 'disable Chrome' : 'enable Chrome'}
        </button>
        <span>Chromium family allowed: {String(Boolean(mgmt.allowChromiumFamily))}</span>
        <button
          type="button"
          className="rounded border border-slate-700 px-2 py-0.5"
          onClick={() => run('chromium', 'family', { allow_chromium_family: !mgmt.allowChromiumFamily })}
        >
          {mgmt.allowChromiumFamily ? 'disable Chromium' : 'enable Chromium'}
        </button>
      </div>

      {note && <p className="mt-3 font-mono text-[11px] text-amber-200">{note}</p>}

      {alerts.length > 0 && (
        <div className="mt-4 space-y-1.5">
          {alerts.map((a, idx) => (
            <div key={idx} className={`flex items-start gap-2 rounded-lg border px-2.5 py-1.5 text-xs ${SEVERITY[a.severity] || SEVERITY.info}`}>
              <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="font-mono">{a.kind}: {a.detail}</span>
            </div>
          ))}
        </div>
      )}

      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th className="py-1.5 pr-3">Engine</th>
              <th className="py-1.5 pr-3">Family</th>
              <th className="py-1.5 pr-3">Qualification</th>
              <th className="py-1.5 pr-3">Ops</th>
              <th className="py-1.5 pr-3">Tasks</th>
              <th className="py-1.5 pr-3">Latency p50/p95</th>
              <th className="py-1.5 pr-3">Control</th>
            </tr>
          </thead>
          <tbody className="text-slate-300">
            {engines.map((e) => (
              <tr key={e.name} className="border-t border-slate-800/70">
                <td className="py-1.5 pr-3">
                  <div className="font-semibold text-slate-100">{e.displayName}</div>
                  <div className="font-mono text-[10px] text-slate-500">
                    {e.name} · {e.installed ? 'installed' : 'not installed'}
                    {e.permittedByMode ? '' : ` · ${e.restriction || 'restricted'}`}
                  </div>
                </td>
                <td className="py-1.5 pr-3 font-mono text-[11px]">{e.family}</td>
                <td className="py-1.5 pr-3 font-mono text-[11px]">{e.qualification}</td>
                <td className="py-1.5 pr-3">
                  <div className="flex flex-wrap gap-1">
                    {OP_LABELS.map(([key, label]) => (
                      <span
                        key={key}
                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                          e.supportedOperations?.[key]
                            ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-200'
                            : 'border-slate-800 bg-slate-950 text-slate-600'
                        }`}
                      >
                        {label}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="py-1.5 pr-3 font-mono text-[11px]">
                  {e.tasksProcessed > 0
                    ? `${e.tasksSuccessful}/${e.tasksProcessed} ok${e.fallbackCount ? ` · ${e.fallbackCount} fb` : ''}`
                    : '0'}
                </td>
                <td className="py-1.5 pr-3 font-mono text-[11px]">
                  {e.tasksProcessed > 0 ? `${fmt(e.medianLatencyMs, 'ms')} / ${fmt(e.p95LatencyMs, 'ms')}` : '—'}
                </td>
                <td className="py-1.5 pr-3">
                  <button
                    type="button"
                    disabled={Boolean(busy) || !e.installed}
                    onClick={() => run(`${e.name} ${e.enabled ? 'disable' : 'enable'}`, 'engine', { engine: e.name, enabled: !e.enabled })}
                    className={`inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 font-mono text-[11px] disabled:opacity-40 ${
                      e.enabled ? 'border-slate-700 text-slate-300' : 'border-slate-800 text-slate-600'
                    }`}
                  >
                    <Power className="h-3 w-3" aria-hidden="true" /> {e.enabled ? 'enabled' : 'disabled'}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
          <div className="font-mono text-[10px] uppercase tracking-wider text-slate-500">Chrome-free tasks</div>
          <div className="mt-1 text-xl font-bold text-white">{fmt(pct.google_chrome_free_task_pct, '%')}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
          <div className="font-mono text-[10px] uppercase tracking-wider text-slate-500">Chromium-free tasks</div>
          <div className="mt-1 text-xl font-bold text-white">{fmt(pct.chromium_family_free_task_pct, '%')}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
          <div className="font-mono text-[10px] uppercase tracking-wider text-slate-500">Browserless discovery</div>
          <div className="mt-1 text-xl font-bold text-white">{fmt(pct.browserless_discovery_pct, '%')}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
          <div className="font-mono text-[10px] uppercase tracking-wider text-slate-500">Lightweight utilization</div>
          <div className="mt-1 text-xl font-bold text-white">{fmt(pct.lightweight_engine_utilization_pct, '%')}</div>
        </div>
      </div>

      <p className="mt-3 font-mono text-[10px] text-slate-500">
        Percentages are computed from measured execution rows (logs/browser/engine_metrics.jsonl) and the
        application ledger — never simulated. Engine enable/disable never authorizes unsupported operations.
      </p>

      <div className="mt-4">
        <div className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
          Resource history (measured governor samples)
        </div>
        {history.length < 2 ? (
          <p className="mt-1 font-mono text-[11px] text-slate-500">
            No history yet — samples are written by the resource governor to logs/browser/resource_history.jsonl.
          </p>
        ) : (
          <div className="mt-2">
            <svg viewBox="0 0 300 60" className="h-16 w-full" preserveAspectRatio="none" role="img"
                 aria-label="automation RSS over recent governor samples">
              {(() => {
                const rss = history.map((r) => Number(r.automation_rss_mb) || 0)
                const max = Math.max(1, ...rss)
                const pts = rss
                  .map((v, i) => `${(i / (rss.length - 1)) * 300},${60 - (v / max) * 56}`)
                  .join(' ')
                return (
                  <>
                    <polyline points={pts} fill="none" stroke="#38bdf8" strokeWidth="1.2" />
                    <line x1="0" y1="60" x2="300" y2="60" stroke="#1e293b" strokeWidth="0.8" />
                  </>
                )
              })()}
            </svg>
            <div className="mt-1 flex flex-wrap gap-x-4 font-mono text-[10px] text-slate-500">
              <span>samples {history.length}</span>
              <span>peak RSS {fmt(Math.max(...history.map((r) => Number(r.automation_rss_mb) || 0)), ' MB')}</span>
              <span>latest state {history[history.length - 1].state || '—'}</span>
              <span>latest avail {fmt(history[history.length - 1].avail_pct, '%')}</span>
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
