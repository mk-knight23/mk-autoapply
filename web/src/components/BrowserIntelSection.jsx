import { Cpu, Activity, AlertTriangle, Gauge, Database } from 'lucide-react'
import EngineManagementSection from './EngineManagementSection'

const STATE_STYLES = {
  green: 'border-emerald-400/40 bg-emerald-400/10 text-emerald-200',
  yellow: 'border-amber-400/40 bg-amber-400/10 text-amber-200',
  orange: 'border-orange-400/40 bg-orange-400/10 text-orange-200',
  red: 'border-rose-400/40 bg-rose-400/10 text-rose-200',
  recovery: 'border-sky-400/40 bg-sky-400/10 text-sky-200',
}

function stateClass(state) {
  return STATE_STYLES[String(state || '').toLowerCase()] || 'border-slate-700 bg-slate-900 text-slate-300'
}

function fmt(value, suffix = '') {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return `${Number.isInteger(value) ? value : value.toFixed(2)}${suffix}`
  return `${value}${suffix}`
}

function Metric({ label, value, hint }) {
  return (
    <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-4">
      <div className="font-mono text-[10px] uppercase tracking-wider text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-bold text-white">{value}</div>
      {hint && <div className="mt-1 font-mono text-[11px] text-slate-400">{hint}</div>}
    </div>
  )
}

export default function BrowserIntelSection({ intel, onRefresh }) {
  if (!intel || intel.error) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-[#0C1930]/80 p-6 text-sm text-slate-400">
        No Browser Intelligence payload in this snapshot.
        {intel?.error ? ` (section error: ${intel.error})` : ''} Start the private dashboard server
        (<code className="font-mono text-amber-200">scripts/web/web_server.py</code>) or run{' '}
        <code className="font-mono text-amber-200">python -m scripts.web.build_web_data</code> to
        include engine, governor and benchmark data.
      </div>
    )
  }

  const engines = intel.engines || []
  const gov = intel.governor || {}
  const snap = gov.snapshot || {}
  const limits = gov.limits || {}
  const bases = gov.bases || {}
  const running = intel.enginesRunning || {}
  const bench = intel.benchmark || { available: false }
  const review = intel.reviewQueue || {}
  const maint = intel.maintenance || { available: false }

  return (
    <div className="space-y-8">
      <div>
        <h2 className="text-2xl font-bold text-white">Browser Intelligence</h2>
        <p className="mt-1 text-sm text-slate-400">
          Engine routing, lightweight runtime health, resource-governor state, the last reproducible
          benchmark and the verification review queue. Generated {intel.generatedAt}.
        </p>
      </div>

      {/* Engine management (operating mode, enable/disable, qualification, measured usage) */}
      {intel.engineManagement && (
        <EngineManagementSection
          management={intel.engineManagement}
          independence={intel.independence}
          resourceHistory={intel.resourceHistory}
          onRefresh={onRefresh}
        />
      )}

      {/* Resource governor */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Gauge className="h-4 w-4 text-amber-300" aria-hidden="true" />
            <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
              Resource governor
            </h3>
          </div>
          <span
            className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] uppercase ${stateClass(gov.state)}`}
          >
            {gov.state || 'unknown'}
          </span>
        </div>
        {gov.error ? (
          <p className="mt-3 text-sm text-rose-300">Governor unavailable: {gov.error}</p>
        ) : (
          <>
            <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Metric
                label="Concurrency limits"
                value={`${fmt(limits.apply)} / ${fmt(limits.discovery)} / ${fmt(limits.engine)}`}
                hint={`apply / discovery / engine (base ${fmt(bases.apply)} / ${fmt(bases.discovery)} / ${fmt(bases.engine)})`}
              />
              <Metric
                label="Available memory"
                value={fmt(snap.availableMemoryPct, '%')}
                hint={`${fmt(snap.availableMemoryMb)} MB free of ${fmt(snap.totalMemoryMb)} MB`}
              />
              <Metric
                label="Automation RSS"
                value={fmt(snap.automationRssMb, ' MB')}
                hint={`${fmt(snap.automationProcesses)} processes`}
              />
              <Metric label="Load per core" value={fmt(snap.loadPerCore)} hint={`1m load · source ${snap.source || '—'}`} />
            </div>
            <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 font-mono text-[11px] text-slate-500">
              <span>poll {fmt(gov.thresholds?.pollIntervalSec, 's')}</span>
              <span>memory soft {fmt(gov.thresholds?.automationMemorySoftMb, ' MB')}</span>
              <span>memory hard {fmt(gov.thresholds?.automationMemoryHardMb, ' MB')}</span>
              <span>recovery samples {fmt(gov.thresholds?.recoveryStableSamples)}</span>
            </div>
          </>
        )}
      </section>

      {/* Engine catalog */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
        <div className="flex items-center gap-2">
          <Cpu className="h-4 w-4 text-sky-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
            Engine catalogue &amp; routing
          </h3>
        </div>
        {engines.length === 0 ? (
          <p className="mt-3 text-sm text-slate-400">No engines reported.</p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-2 pr-4">Engine</th>
                  <th className="py-2 pr-4">Kind</th>
                  <th className="py-2 pr-4">Installed</th>
                  <th className="py-2 pr-4">Routable</th>
                  <th className="py-2 pr-4">Discovery</th>
                  <th className="py-2 pr-4">Application</th>
                  <th className="py-2 pr-4">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {engines.map((e) => (
                  <tr key={e.name} className="text-slate-300">
                    <td className="py-2 pr-4 font-mono text-slate-100">
                      {e.name}
                      {e.pinnedVersion ? <span className="text-slate-500"> v{e.pinnedVersion}</span> : null}
                    </td>
                    <td className="py-2 pr-4">{e.kind || '—'}</td>
                    <td className="py-2 pr-4">{e.installed ? 'yes' : 'no'}</td>
                    <td className="py-2 pr-4">
                      <span
                        className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                          e.available
                            ? 'bg-emerald-400/10 text-emerald-200'
                            : 'bg-slate-800 text-slate-400'
                        }`}
                      >
                        {e.available ? 'active' : 'gated'}
                      </span>
                    </td>
                    <td className="py-2 pr-4">{e.discovery ? 'yes' : 'no'}</td>
                    <td className="py-2 pr-4">{e.application ? 'yes' : 'no'}</td>
                    <td className="py-2 pr-4 font-mono text-[11px] text-slate-400">{(e.reason || '').slice(0, 80)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Running engines */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-emerald-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
            Lightweight engine processes
          </h3>
        </div>
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 font-mono text-[11px] text-slate-400">
          <span>managed {fmt(running.managedCount)}</span>
          <span>idle-eligible {fmt(running.eligibleCount)}</span>
          <span className={running.orphanCount > 0 ? 'text-amber-300' : ''}>
            orphans {fmt(running.orphanCount)}
          </span>
        </div>
        {Array.isArray(running.managed) && running.managed.length > 0 ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-2 pr-4">Engine</th>
                  <th className="py-2 pr-4">PID</th>
                  <th className="py-2 pr-4">Port</th>
                  <th className="py-2 pr-4">Age</th>
                  <th className="py-2 pr-4">RSS</th>
                  <th className="py-2 pr-4">CDP</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {running.managed.map((m) => (
                  <tr key={`${m.name}-${m.pid}`} className="text-slate-300">
                    <td className="py-2 pr-4 font-mono text-slate-100">{m.name}</td>
                    <td className="py-2 pr-4 font-mono">{m.pid}</td>
                    <td className="py-2 pr-4 font-mono">{m.port}</td>
                    <td className="py-2 pr-4">{fmt(m.ageSec, 's')}</td>
                    <td className="py-2 pr-4">{fmt(m.rssMb, ' MB')}</td>
                    <td className="py-2 pr-4">{m.cdpReady ? 'ready' : 'down'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-3 text-sm text-slate-400">
            No lightweight engine processes running (engines start per discovery request and shut down
            afterwards).
          </p>
        )}
      </section>

      {/* Benchmark */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Database className="h-4 w-4 text-amber-300" aria-hidden="true" />
            <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
              Engine benchmark (local fixtures)
            </h3>
          </div>
          {bench.available && (
            <span className="font-mono text-[11px] text-slate-500">
              {bench.generatedAt} · repeats {fmt(bench.repeats)} · orphans {fmt(bench.orphansAfterRun)}
            </span>
          )}
        </div>
        {!bench.available || !Array.isArray(bench.engines) || bench.engines.length === 0 ? (
          <p className="mt-3 text-sm text-slate-400">
            No benchmark results found (run{' '}
            <code className="font-mono text-amber-200">scripts/ops/bench_engines.py</code>).
          </p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-2 pr-4">Engine</th>
                  <th className="py-2 pr-4">Workloads</th>
                  <th className="py-2 pr-4">Idle RSS</th>
                  <th className="py-2 pr-4">Peak RSS</th>
                  <th className="py-2 pr-4">Launch</th>
                  <th className="py-2 pr-4">Shutdown</th>
                  <th className="py-2 pr-4">4-worker RSS</th>
                  <th className="py-2 pr-4">CPU s</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {bench.engines.map((b) => {
                  const four = (b.workers || []).find((w) => w.label === '4w') || (b.workers || [])[0]
                  return (
                    <tr key={b.name} className="text-slate-300">
                      <td className="py-2 pr-4 font-mono text-slate-100">{b.name}</td>
                      <td className="py-2 pr-4">
                        {b.workloadsPassed}/{b.workloadsTotal}
                      </td>
                      <td className="py-2 pr-4">{b.idleRssMb === null || b.idleRssMb === undefined ? '—' : `${b.idleRssMb} MB`}</td>
                      <td className="py-2 pr-4">{b.peakRssMb === null || b.peakRssMb === undefined ? '—' : `${b.peakRssMb} MB`}</td>
                      <td className="py-2 pr-4">{fmt(b.launchSec, 's')}</td>
                      <td className="py-2 pr-4">{fmt(b.shutdownSec, 's')}</td>
                      <td className="py-2 pr-4">{four ? `${four.aggregateRssMb} MB` : '—'}</td>
                      <td className="py-2 pr-4">{fmt(b.cpuSecondsUsed)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Review queue */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
        <div className="flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
            Verification review queue
          </h3>
        </div>
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 font-mono text-[11px] text-slate-400">
          <span>pending reconciliation {fmt(review.pendingCount)}</span>
          <span>intents {fmt(review.intents)}</span>
          <span>outcomes {fmt(review.outcomes)}</span>
          {review.states &&
            Object.entries(review.states).map(([state, count]) => (
              <span key={state}>
                {state} {count}
              </span>
            ))}
        </div>
        {Array.isArray(review.rows) && review.rows.length > 0 ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-2 pr-4">Attempt</th>
                  <th className="py-2 pr-4">Platform</th>
                  <th className="py-2 pr-4">State</th>
                  <th className="py-2 pr-4">URL</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {review.rows.map((r) => (
                  <tr key={r.attemptId} className="text-slate-300">
                    <td className="py-2 pr-4 font-mono">{r.attemptId}</td>
                    <td className="py-2 pr-4">{r.platform || '—'}</td>
                    <td className="py-2 pr-4 font-mono text-amber-200">{r.state}</td>
                    <td className="max-w-md truncate py-2 pr-4 font-mono text-[11px] text-slate-400">
                      {r.url || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-3 text-sm text-slate-400">
            Queue empty — no unconfirmed submissions waiting for reconciliation
            {review.enabled === false ? ' (verification ledger not enabled for this workspace).' : '.'}
          </p>
        )}
      </section>

      {/* Maintenance */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/80 p-5">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">Maintenance</h3>
        {maint.available ? (
          <p className="mt-2 font-mono text-[11px] text-slate-400">
            latest tick {maint.timestamp} ({maint.file}) · engines managed {fmt(maint.engines?.managed)} ·
            orphans {fmt(maint.engines?.orphans)} · shutdown {fmt(maint.engines?.shutdown)}
          </p>
        ) : (
          <p className="mt-2 text-sm text-slate-400">
            No maintenance report found (run{' '}
            <code className="font-mono text-amber-200">scripts/ops/maintenance_tick.py --engine-hygiene</code>).
          </p>
        )}
      </section>
    </div>
  )
}
