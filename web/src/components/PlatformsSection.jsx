import React, { useState } from 'react'
import { Check, Copy, Terminal, Code2, ArrowUpRight } from 'lucide-react'

export default function PlatformsSection({ platforms = [], atsBreakdown = {} }) {
  const [selectedId, setSelectedId] = useState(platforms[0]?.id || 'ziprecruiter')
  const [copiedId, setCopiedId] = useState(null)

  const active = platforms.find((p) => p.id === selectedId) || platforms[0]

  const copyCommand = async (id, cmd) => {
    try {
      await navigator.clipboard.writeText(cmd)
      setCopiedId(id)
      setTimeout(() => setCopiedId(null), 1800)
    } catch {
      // Fallback ignored gracefully if clipboard unavailable
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-white">Platform Drivers &amp; Automation Matrix</h2>
          <p className="mt-1 text-sm text-slate-400">
            Modular <code className="font-mono text-blue-300">core/platforms/</code> drivers sharing one persistent Chrome CDP window and common answer/throttle layer.
          </p>
        </div>
      </div>

      {/* Platform Selector Grid */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {platforms.map((plat) => {
          const isSelected = plat.id === selectedId
          const sub = plat.counts?.submitted || 0
          return (
            <button
              key={plat.id}
              type="button"
              onClick={() => setSelectedId(plat.id)}
              className={`cursor-pointer rounded-2xl border p-4 text-left transition ${
                isSelected
                  ? 'border-blue-500 bg-blue-950/40 shadow-lg shadow-blue-950/30'
                  : 'border-slate-800/90 bg-[#0B1120]/80 hover:border-slate-700'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-semibold text-white">{plat.name}</div>
                  <div className="mt-0.5 font-mono text-xs text-slate-400">{plat.mode}</div>
                </div>
                <span className="rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-xs text-emerald-400 tabular-nums">
                  {sub.toLocaleString()} sent
                </span>
              </div>
              <div className="mt-3 flex items-center justify-between text-xs">
                <span className="text-slate-400">{plat.status}</span>
                <span className="font-mono text-blue-300 tabular-nums">{plat.conversionPct}% conv</span>
              </div>
            </button>
          )
        })}
      </div>

      {/* Selected Platform Deep-Dive */}
      {active && (
        <div className="rounded-3xl border border-slate-800 bg-[#0B1120]/95 p-6 sm:p-8">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-5">
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <h3 className="text-xl font-bold text-white">{active.name}</h3>
                <span className="rounded-full border border-blue-500/30 bg-blue-500/10 px-3 py-0.5 font-mono text-xs text-blue-300">
                  {active.status}
                </span>
              </div>
              <p className="mt-1.5 flex items-center gap-2 font-mono text-xs text-slate-400">
                <Code2 className="h-3.5 w-3.5 text-slate-500" aria-hidden="true" />
                {active.driverPath}
              </p>
            </div>

            <div className="flex flex-wrap gap-3 font-mono text-xs tabular-nums">
              <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-center">
                <div className="text-slate-400">Submitted</div>
                <div className="text-base font-bold text-emerald-400">{(active.counts?.submitted || 0).toLocaleString()}</div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-950 px-3.5 py-2 text-center">
                <div className="text-slate-400">Skipped</div>
                <div className="text-base font-bold text-slate-200">{(active.counts?.skipped || 0).toLocaleString()}</div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-950 px-3.5 py-2 text-center">
                <div className="text-slate-400">Failed</div>
                <div className="text-base font-bold text-amber-400">{active.counts?.failed || 0}</div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-950 px-3.5 py-2 text-center">
                <div className="text-slate-400">Dry Run</div>
                <div className="text-base font-bold text-blue-400">{active.counts?.dry_run || 0}</div>
              </div>
            </div>
          </div>

          <div className="mt-6 grid gap-6 lg:grid-cols-12">
            <div className="space-y-3 lg:col-span-7">
              <h4 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                Engineering Implementation Details
              </h4>
              <ul className="space-y-2.5">
                {active.highlights.map((bullet, idx) => (
                  <li
                    key={idx}
                    className="flex items-start gap-2.5 rounded-xl border border-slate-800/80 bg-slate-950/60 p-3 text-sm leading-relaxed text-slate-300"
                  >
                    <ArrowUpRight className="mt-0.5 h-4 w-4 shrink-0 text-blue-400" aria-hidden="true" />
                    <span>{bullet}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="space-y-4 lg:col-span-5">
              <div className="rounded-2xl border border-slate-800 bg-slate-950 p-4">
                <div className="mb-2 flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 font-mono text-xs text-slate-400">
                    <Terminal className="h-3.5 w-3.5 text-blue-400" aria-hidden="true" />
                    Launch Command
                  </span>
                  <button
                    type="button"
                    onClick={() => copyCommand(active.id, active.command)}
                    className="cursor-pointer inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-slate-300 transition hover:border-blue-500 hover:text-white"
                  >
                    {copiedId === active.id ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" aria-hidden="true" />
                        Copy
                      </>
                    )}
                  </button>
                </div>
                <pre className="overflow-x-auto whitespace-pre-wrap break-all font-mono text-xs leading-relaxed text-blue-200">
                  {active.command}
                </pre>
              </div>

              {active.id === 'ats' && Object.keys(atsBreakdown).length > 0 && (
                <div className="rounded-2xl border border-slate-800 bg-slate-950 p-4">
                  <h4 className="mb-3 font-mono text-xs uppercase tracking-wider text-slate-400">
                    ATS Provider Breakdown (CSV History)
                  </h4>
                  <div className="space-y-2">
                    {Object.entries(atsBreakdown).map(([provider, counts]) => (
                      <div key={provider} className="flex items-center justify-between text-xs font-mono">
                        <span className="uppercase text-slate-200">{provider}</span>
                        <span className="text-slate-400 tabular-nums">
                          <span className="text-emerald-400">{counts.submitted || 0} sent</span> · {counts.skipped || 0} skip · {counts.failed || 0} fail
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="rounded-2xl border border-slate-800/80 bg-slate-950/60 p-4 text-xs text-slate-300">
                <strong className="text-white">Simultaneous Execution:</strong> Pair any browser UI driver with another isolated tab via{' '}
                <code className="font-mono text-amber-300">--platform wellfound,ziprecruiter</code> inside one Chrome CDP window.
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
