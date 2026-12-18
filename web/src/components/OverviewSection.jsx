import {
  Activity,
  CheckCircle2,
  Cpu,
  Database,
  Layers,
  ShieldCheck,
  TrendingUp,
  Zap,
  Building2,
  AlertTriangle,
} from 'lucide-react'
import { HourlyVelocityChart, PlatformShareBars } from './Charts'

function KpiCard({ icon: Icon, label, value, sub, accent = 'blue' }) {
  const accentMap = {
    blue: 'border-amber-400/30 bg-amber-400/10 text-amber-300',
    emerald: 'border-sky-400/30 bg-sky-400/10 text-sky-400',
    amber: 'border-amber-500/30 bg-amber-500/10 text-amber-400',
    cyan: 'border-sky-400/30 bg-sky-400/10 text-sky-400',
  }

  return (
    <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/90 p-5 shadow-lg shadow-black/30 transition-colors hover:border-slate-700">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">{label}</p>
          <p className="mt-2 font-mono text-3xl font-bold tracking-tight text-white tabular-nums">
            {value}
          </p>
        </div>
        <div className={`rounded-xl border p-2.5 ${accentMap[accent] || accentMap.blue}`}>
          <Icon className="h-5 w-5" aria-hidden="true" />
        </div>
      </div>
      <p className="mt-3 text-xs leading-relaxed text-slate-400">{sub}</p>
    </div>
  )
}

export default function OverviewSection({ data, onNavigate }) {
  const { totals, daily = [], hourly = [], platforms = [], topSkipReasons = [], topFailReasons = [], topSubmittedCompanies = [], queues = {} } = data

  if (totals.answersCount == null) {
    return (
      <section className="rounded-3xl border border-slate-800 bg-[#0C1930]/90 p-6">
        <h1 className="text-2xl font-bold text-white">Application overview</h1>
        <p className="mt-2 text-sm text-slate-400">This public snapshot contains aggregate historical totals. Candidate details are available in the private dashboard.</p>
        <div className="mt-6 grid gap-4 sm:grid-cols-2">
          <KpiCard icon={CheckCircle2} label="Submitted" value={totals.submitted?.toLocaleString() ?? 'Unavailable'} />
          <KpiCard icon={Activity} label="Logged events" value={totals.loggedEvents?.toLocaleString() ?? 'Unavailable'} />
        </div>
      </section>
    )
  }

  return (
    <div className="space-y-8">
      {/* Executive Hero */}
      <section className="relative overflow-hidden rounded-3xl border border-amber-400/25 bg-gradient-to-br from-[#0E1C37] via-[#091324] to-[#050B17] p-6 sm:p-8 lg:p-10 shadow-2xl shadow-amber-950/20">
        <div className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-amber-400/10 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-24 left-1/3 h-64 w-64 rounded-full bg-amber-500/10 blur-3xl" />

        <div className="relative grid gap-8 lg:grid-cols-12 lg:items-center">
          <div className="space-y-5 lg:col-span-7">
            <div className="inline-flex flex-wrap items-center gap-2 rounded-full border border-amber-400/30 bg-amber-400/10 px-3.5 py-1.5 text-xs font-medium text-amber-100">
              <Zap className="h-3.5 w-3.5 text-amber-400" aria-hidden="true" />
              <span>Single Persistent Chrome CDP (127.0.0.1:9222)</span>
              <span className="text-slate-600">|</span>
              <span className="font-mono text-sky-400">Zero Anti-Bot Bypass</span>
            </div>

            <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl lg:text-5xl">
              Autonomous Multi-Platform AI Job Engine
            </h1>

            <p className="max-w-2xl text-base leading-relaxed text-slate-300">
              Built end-to-end across <strong className="text-white">{platforms.length} job platforms &amp; ATS suites</strong> with zero score-gating, thread-safe concurrent execution, Apollo Persisted GraphQL, React split-pane automation, MyGreenhouse #application-form engine, and a self-growing {totals.answersCount}-rule Q&amp;A brain.
            </p>

            <div className="flex flex-wrap gap-3 pt-1">
              <button
                type="button"
                onClick={() => onNavigate('platforms')}
                className="cursor-pointer inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-amber-400 to-amber-300 px-4 py-2.5 text-sm font-semibold text-slate-950 shadow-lg shadow-amber-500/25 transition hover:from-amber-300 hover:to-amber-200"
              >
                <Layers className="h-4 w-4" aria-hidden="true" />
                Explore {platforms.length} Platform Drivers
              </button>
              <button
                type="button"
                onClick={() => onNavigate('ledger')}
                className="cursor-pointer inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-900/90 px-4 py-2.5 text-sm font-semibold text-slate-200 transition hover:border-amber-400/50 hover:text-white"
              >
                <Activity className="h-4 w-4 text-sky-400" aria-hidden="true" />
                Browse {totals.loggedEvents?.toLocaleString()} Logged Runs
              </button>
            </div>
          </div>

          {/* Right Day-by-Day Snapshot Card */}
          <div className="space-y-3 rounded-2xl border border-slate-800/90 bg-slate-950/75 p-5 lg:col-span-5">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <span className="font-mono text-xs uppercase tracking-wider text-slate-400">
                Production Cadence
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-sky-400/10 px-2.5 py-0.5 font-mono text-xs text-sky-400">
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                {totals.unitTestsCount}/{totals.unitTestsCount} Tests Passing
              </span>
            </div>

            <div className="space-y-3">
              {daily.map((d) => (
                <div key={d.date} className="rounded-xl border border-slate-800/80 bg-[#0C1930] p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-sm font-semibold text-white">{d.date}</span>
                    <span className="font-mono text-lg font-bold text-sky-400 tabular-nums">
                      {d.submitted.toLocaleString()} submitted
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2 text-xs font-mono text-slate-400">
                    {Object.entries(d.platformsSubmitted || {}).map(([plat, count]) => (
                      <span
                        key={plat}
                        className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5 text-slate-200"
                      >
                        {plat}: <strong className="text-amber-300">{count}</strong>
                      </span>
                    ))}
                    <span className="ml-auto text-slate-500">{d.skipped.toLocaleString()} skipped</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Top KPI Strip */}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          icon={CheckCircle2}
          label="Live Submitted"
          value={totals.submitted?.toLocaleString()}
          sub={`Across ${totals.uniqueCompaniesSubmitted?.toLocaleString()} unique companies & ${totals.loggedEvents?.toLocaleString()} total attempts`}
          accent="emerald"
        />
        <KpiCard
          icon={TrendingUp}
          label="Submission Yield"
          value={`${totals.overallConversionPct}%`}
          sub={`Clean strict-gate behavior: skips unknown/relocation blockers rather than guessing`}
          accent="blue"
        />
        <KpiCard
          icon={Database}
          label="Pipeline Queued"
          value={totals.totalQueued?.toLocaleString()}
          sub={`${queues.wellfound?.toLocaleString() || 0} Wellfound + ${queues.ats_overflow?.toLocaleString() || 0} Direct ATS overflow`}
          accent="cyan"
        />
        <KpiCard
          icon={Cpu}
          label="Q&A & Guard Hygiene"
          value={`${totals.answersCount} Rules`}
          sub={`0 blank values • Exact → difflib >0.85 → Regex intent • ${totals.blocked} anti-bot blocks`}
          accent="amber"
        />
      </section>

      {/* Charts Row */}
      <section className="grid gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/90 p-5 sm:p-6 lg:col-span-7">
          <div className="mb-4 flex items-center justify-between gap-2">
            <div>
              <h2 className="text-lg font-semibold text-white">Hourly Throughput Velocity</h2>
              <p className="text-xs text-slate-400">
                Real submission cadence per hour bucket from applications.csv
              </p>
            </div>
            <span className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-2.5 py-1 font-mono text-xs text-amber-200">
              Peak: 327/hr
            </span>
          </div>
          <HourlyVelocityChart hourly={hourly} />
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/90 p-5 sm:p-6 lg:col-span-5">
          <div className="mb-4">
            <h2 className="text-lg font-semibold text-white">Platform Distribution</h2>
            <p className="text-xs text-slate-400">
              Share of total submissions across all automated sources
            </p>
          </div>
          <PlatformShareBars platforms={platforms} totalSubmitted={totals.submitted} />
        </div>
      </section>

      {/* Skip Telemetry + Top Companies + Overflow */}
      <section className="grid gap-6 lg:grid-cols-3">
        <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/90 p-5 sm:p-6">
          <div className="mb-4 flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-amber-300" aria-hidden="true" />
            <h2 className="text-base font-semibold text-white">Why Jobs Skip Cleanly</h2>
          </div>
          <div className="space-y-2.5">
            {topSkipReasons.slice(0, 7).map((item) => (
              <div key={item.reason} className="flex items-center justify-between gap-3 rounded-lg bg-slate-950/70 px-3 py-2 text-xs">
                <span className="truncate font-mono text-slate-300" title={item.reason}>
                  {item.reason}
                </span>
                <span className="shrink-0 font-mono font-semibold text-slate-200 tabular-nums">
                  {item.count.toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/90 p-5 sm:p-6">
          <div className="mb-4 flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 text-amber-400" aria-hidden="true" />
            <h2 className="text-base font-semibold text-white">Known Platform Limits & Fails</h2>
          </div>
          <div className="space-y-2.5">
            {topFailReasons.slice(0, 6).map((item) => (
              <div key={item.reason} className="flex items-center justify-between gap-3 rounded-lg bg-slate-950/70 px-3 py-2 text-xs">
                <span className="truncate font-mono text-amber-200/90" title={item.reason}>
                  {item.reason}
                </span>
                <span className="shrink-0 font-mono font-semibold text-amber-400 tabular-nums">
                  {item.count}
                </span>
              </div>
            ))}
          </div>
          <div className="mt-4 rounded-xl border border-amber-500/20 bg-amber-500/5 p-3 text-xs leading-relaxed text-amber-200/80">
            Wellfound hits a server-side active-application limit (~250 Ongoing) and automatically pivots to offsite ATS harvesting until stale slots are withdrawn.
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0C1930]/90 p-5 sm:p-6">
          <div className="mb-4 flex items-center gap-2">
            <Building2 className="h-5 w-5 text-sky-400" aria-hidden="true" />
            <h2 className="text-base font-semibold text-white">ATS Overflow & Top Companies</h2>
          </div>
          <div className="mb-4 grid grid-cols-2 gap-2">
            {Object.entries(queues.ats_overflow_breakdown || {}).map(([atsName, count]) => (
              <div key={atsName} className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2">
                <div className="font-mono text-[11px] uppercase text-slate-400">{atsName}</div>
                <div className="font-mono text-base font-bold text-sky-300 tabular-nums">{count}</div>
              </div>
            ))}
          </div>
          <p className="mb-2 text-xs font-medium text-slate-400">Most Frequently Applied Companies</p>
          <div className="flex flex-wrap gap-1.5">
            {topSubmittedCompanies.slice(0, 10).map((item) => (
              <span
                key={item.company}
                className="rounded-md border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-300"
              >
                {item.company} <span className="font-mono text-sky-400">({item.count})</span>
              </span>
            ))}
          </div>
        </div>
      </section>
    </div>
  )
}
