import React from 'react'
import { Activity, AlertTriangle, Wrench, Radar, CheckCircle2 } from 'lucide-react'

export default function SessionSection({ report }) {
  if (!report) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-[#0B1120]/80 p-6 text-sm text-slate-400">
        No session report in this snapshot. Run{' '}
        <code className="font-mono text-blue-300">python scripts/web/build_web_data.py</code> to regenerate.
      </div>
    )
  }

  const platforms = report.platforms || []
  const changes = report.changes || []
  const ceilings = report.ceilings || []
  const discovery = report.discovery || []

  return (
    <div className="space-y-8">
      <div>
        <h2 className="text-2xl font-bold text-white">Today&apos;s Session</h2>
        <p className="mt-1 text-sm text-slate-400">
          Everything below is measured from <code className="font-mono text-blue-300">applications.csv</code> and the
          run logs on <span className="font-mono text-slate-300">{report.day}</span>. Changes and ceilings are the
          work actually performed against this repository.
        </p>
      </div>

      {/* Headline numbers */}
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-2xl border border-emerald-500/25 bg-emerald-500/10 p-5">
          <div className="flex items-center gap-2 text-emerald-300">
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
            <span className="text-xs font-semibold uppercase tracking-wide">Submitted today</span>
          </div>
          <div className="mt-2 text-4xl font-bold text-white">{report.submittedToday}</div>
          <div className="mt-1 font-mono text-[11px] text-emerald-300/80">confirmed by the platform, zero duplicates</div>
        </div>
        <div className="rounded-2xl border border-blue-500/25 bg-blue-500/10 p-5">
          <div className="flex items-center gap-2 text-blue-300">
            <Activity className="h-4 w-4" aria-hidden="true" />
            <span className="text-xs font-semibold uppercase tracking-wide">Answer bank</span>
          </div>
          <div className="mt-2 text-4xl font-bold text-white">{report.answerBankSize}</div>
          <div className="mt-1 font-mono text-[11px] text-blue-300/80">resolved screening rules</div>
        </div>
        <div className="rounded-2xl border border-amber-500/25 bg-amber-500/10 p-5">
          <div className="flex items-center gap-2 text-amber-300">
            <AlertTriangle className="h-4 w-4" aria-hidden="true" />
            <span className="text-xs font-semibold uppercase tracking-wide">Ceilings hit</span>
          </div>
          <div className="mt-2 text-4xl font-bold text-white">{ceilings.length}</div>
          <div className="mt-1 font-mono text-[11px] text-amber-300/80">platform limits, not bugs</div>
        </div>
      </div>

      {/* Per-platform today */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0B1120]/80 p-5">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">Platforms today</h3>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wide text-slate-500">
                <th className="pb-2 pr-4 font-medium">Platform</th>
                <th className="pb-2 pr-4 font-medium text-right">Submitted</th>
                <th className="pb-2 pr-4 font-medium text-right">Skipped</th>
                <th className="pb-2 pr-4 font-medium text-right">Failed</th>
                <th className="pb-2 font-medium text-right">Blocked</th>
              </tr>
            </thead>
            <tbody className="font-mono">
              {platforms.map((p) => (
                <tr key={p.platform} className="border-b border-slate-900/70 last:border-0">
                  <td className="py-2 pr-4 font-sans text-slate-200">{p.platform}</td>
                  <td className="py-2 pr-4 text-right text-emerald-300">{p.submitted}</td>
                  <td className="py-2 pr-4 text-right text-slate-400">{p.skipped}</td>
                  <td className="py-2 pr-4 text-right text-rose-300/90">{p.failed}</td>
                  <td className="py-2 text-right text-amber-300/90">{p.blocked}</td>
                </tr>
              ))}
              {platforms.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-3 font-sans text-slate-500">No applications logged today.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* What was broken */}
      <section>
        <div className="flex items-center gap-2">
          <Wrench className="h-4 w-4 text-blue-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">What was broken, and why</h3>
        </div>
        <div className="mt-3 space-y-3">
          {changes.map((c, i) => (
            <div key={`${c.area}-${i}`} className="rounded-2xl border border-slate-800/90 bg-[#0B1120]/80 p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-md bg-blue-500/15 px-2 py-0.5 font-mono text-[11px] text-blue-300">{c.area}</span>
                <span className="text-sm font-medium text-slate-200">{c.symptom}</span>
              </div>
              <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-wide text-rose-300/80">Cause</dt>
                  <dd className="mt-0.5 text-slate-400">{c.cause}</dd>
                </div>
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-wide text-emerald-300/80">Fix</dt>
                  <dd className="mt-0.5 text-slate-300">{c.fix}</dd>
                </div>
              </dl>
            </div>
          ))}
        </div>
      </section>

      {/* Ceilings */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0B1120]/80 p-5">
        <div className="flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">Where each channel stops</h3>
        </div>
        <ul className="mt-4 space-y-3">
          {ceilings.map((c) => (
            <li key={c.channel} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-slate-900/70 pb-3 last:border-0 last:pb-0">
              <span className="w-36 shrink-0 font-mono text-xs text-slate-300">{c.channel}</span>
              <span className="rounded-md bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] text-amber-300">{c.state}</span>
              <span className="text-sm text-slate-400">{c.detail}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Discovery */}
      <section className="rounded-2xl border border-slate-800/90 bg-[#0B1120]/80 p-5">
        <div className="flex items-center gap-2">
          <Radar className="h-4 w-4 text-emerald-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-300">Job discovery sources</h3>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          {discovery.map((d) => (
            <div key={d.source} className="rounded-xl border border-slate-800 bg-slate-950/40 p-4">
              <div className="font-medium text-slate-200">{d.source}</div>
              <p className="mt-1 text-xs text-slate-400">{d.detail}</p>
              <div className="mt-2 font-mono text-[11px] text-emerald-300/80">{d.markets}</div>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
