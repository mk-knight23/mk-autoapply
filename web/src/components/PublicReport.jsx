import { useState } from 'react'
import { ArrowUpRight, BarChart3, CalendarDays, ChartColumn, Database, Download, Info, Layers, TerminalSquare } from 'lucide-react'
import snapshot from '../data/snapshot.json'

const tabs = [
  ['Overview', ChartColumn],
  ['Daily activity', CalendarDays],
  ['Platforms', Layers],
  ['Methodology', Info],
]
const metrics = [
  ['submitted', 'Submitted'],
  ['submissionUnknown', 'Unknown'],
  ['needsReview', 'Review'],
  ['failed', 'Failed'],
  ['blocked', 'Blocked'],
  ['skipped', 'Skipped'],
  ['dryRun', 'Dry runs'],
  ['loggedEvents', 'Events'],
]
const n = value => (value || 0).toLocaleString('en-US')
const date = (iso, year = false) => new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', {
  timeZone: 'UTC', day: 'numeric', month: 'short', year: year ? 'numeric' : undefined,
})
const panel = 'rounded-2xl border border-slate-800 bg-[#0c1628]'
const muted = 'text-sm leading-relaxed text-slate-400'

function Totals({ data, scope, onSelect }) {
  const { totals, daily } = data
  const days = Object.entries(daily)
  const max = Math.max(1, ...days.map(([, counts]) => counts.submitted || 0))
  const [selected, setSelected] = useState(days.length - 1)
  const [day, count] = days[selected]
  return <>
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {[
        ['Recorded submissions', totals.submitted, 'text-amber-300'],
        ['Distinct submitted URLs', totals.distinctUrls, 'text-sky-300'],
        ['Unknown outcomes', totals.submissionUnknown, 'text-orange-300'],
        ['All recorded events', totals.loggedEvents, 'text-white'],
      ].map(([label, value, color]) => (
        <div key={label} className={panel + ' p-4 sm:p-5'}>
          <div className="text-sm text-slate-300">{label}</div>
          <div className={'mt-2 text-3xl font-semibold tabular-nums sm:text-4xl ' + color}>{n(value)}</div>
        </div>
      ))}
    </div>
    <div className="mt-4 grid gap-4 lg:grid-cols-[1.8fr_1fr]">
      <section className={panel + ' min-w-0 p-5 sm:p-6'}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Submissions by day</h2>
          <button type="button" onClick={() => onSelect('Daily activity')} className="cursor-pointer text-sm text-sky-300 hover:underline">See all days →</button>
        </div>
        <p aria-live="polite" className="mt-3 text-sm text-slate-300">
          {date(day)} · <strong className="text-amber-300">{n(count.submitted)} submitted</strong> · {n(count.submissionUnknown)} unknown
        </p>
        <div className="mt-6 flex h-40 gap-0.5 border-b border-slate-700 sm:gap-1" aria-label="Daily submission counts">
          {days.map(([iso, values], i) => (
            <button key={iso} type="button" className="flex h-full min-w-0 flex-1 cursor-pointer items-end justify-center rounded-t bg-slate-800/30"
              aria-label={date(iso) + ', ' + n(values.submitted) + ' submitted'} aria-pressed={i === selected}
              onFocus={() => setSelected(i)} onMouseEnter={() => setSelected(i)} onClick={() => setSelected(i)}>
              <span className={'w-full max-w-14 rounded-t-sm ' + (selected === i ? 'bg-amber-300' : 'bg-sky-400/75')}
                style={{ height: (values.submitted || 0) * 100 / max + '%' }} />
            </button>
          ))}
        </div>
        <div className="mt-2 flex justify-between text-xs text-slate-400"><span>{date(days[0][0])}</span><span>{date(days.at(-1)[0])}</span></div>
        <p className={muted + ' mt-4'}>Select a bar for its count. Dates without any ledger events are omitted.</p>
      </section>
      <section className={panel + ' p-5 sm:p-6'}>
        <h2 className="text-lg font-semibold">Event breakdown</h2>
        <dl className="mt-3 divide-y divide-slate-800">
          {metrics.slice(0,-1).map(([id,label]) => <div key={id} className="flex justify-between py-2 text-sm">
            <dt className="text-slate-300">{label}</dt><dd className="font-mono">{n(totals[id])}</dd>
          </div>)}
        </dl>
      </section>
    </div>
    <p className={muted + ' mt-4'}>{scope === 'history' ? 'Operating ledger' : 'Candidate ledgers'} · {n((totals.submittedWithUrl || 0) - totals.distinctUrls)} repeat URL entries · {n((totals.submitted || 0) - (totals.submittedWithUrl || 0))} submitted entries without URLs.</p>
  </>
}

function Table({ data, byDay, scope }) {
  const rows = Object.entries(byDay ? data.daily : data.platforms)
  if (byDay) rows.reverse()
  const label = byDay ? 'Date' : 'Source'
  const csv = [[label, ...metrics.map(([,title]) => title)], ...rows.map(([key,counts]) =>
    [key, ...metrics.map(([id]) => counts[id] || 0)])].map(row => row.join(',')).join('\r\n')
  return <section className={panel + ' overflow-hidden'}>
    <div className="flex flex-wrap items-center justify-between gap-3 p-5">
      <h2 className="text-lg font-semibold">{byDay ? 'Daily activity' : 'Platforms and sources'}</h2>
      <a className="flex items-center gap-2 text-sm text-sky-300 hover:underline"
        href={'data:text/csv;charset=utf-8,' + encodeURIComponent(csv)} download={'mk-autoapply-' + scope + '-' + label + '.csv'}>
        <Download size={16} /> Download totals
      </a>
    </div>
    <div className="overflow-x-auto" role="region" aria-label={label + ' breakdown'} tabIndex={0}>
      <table className="w-full whitespace-nowrap text-right text-sm tabular-nums">
        <thead className="bg-slate-800 text-slate-300"><tr>
          <th className="p-3 text-left">{label}</th>
          {metrics.map(([id,title]) => <th className="p-3" key={id}>{title}</th>)}
        </tr></thead>
        <tbody className="divide-y divide-slate-800">{[...rows, ['Total', data.totals]].map(([key,counts]) =>
          <tr key={key} className="last:bg-slate-800 last:font-bold hover:bg-slate-800/70">
            <th className="sticky left-0 bg-[#101c30] p-3 text-left font-medium">{key}</th>
            {metrics.map(([id]) => <td key={id} className={'p-3 ' + (id === 'submitted' ? 'text-amber-300' : 'text-slate-300')}>{n(counts[id])}</td>)}
          </tr>)}</tbody>
      </table>
    </div>
    <p className={'p-5 ' + muted}>{byDay ? 'The ledger records each date in its original local time.' : 'ATS groups employer application systems under a single source. The table includes historical integrations.'}</p>
  </section>
}

function Methodology() {
  return <div className="grid gap-4 sm:grid-cols-2">
    {[
      ['How applications work', 'MK AutoApply runs in a private browser session. It checks eligibility, uses approved answers and records the outcome of each attempt. Dry runs skip submission.'],
      ['What the totals mean', 'Submitted means the ledger recorded a submission. It does not establish employer receipt, a unique job or an interview. A single job may have multiple events.'],
      ['Unknown and review', 'Unknown means the final outcome could not be established. Review means human attention was requested. Neither is counted as submitted.'],
      ['How we protect privacy', 'This report publishes counts grouped by date and source. Résumés, identities, companies, answers, links to jobs and screenshots remain private.'],
    ].map(([title,copy]) => <section key={title} className={panel + ' p-6'}>
      <h2 className="mb-2 text-lg font-semibold">{title}</h2><p className={muted}>{copy}</p>
    </section>)}
  </div>
}

export default function PublicReport() {
  const [scope, setScope] = useState('history')
  const [tab, setTab] = useState('Overview')
  const data = snapshot[scope]
  const dates = Object.keys(data.daily)
  return <div className="min-h-screen bg-[#060B18] text-slate-100">
    <header className="border-b border-slate-800">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-8">
        <div className="flex items-center gap-2 font-semibold"><TerminalSquare className="text-amber-300"/>MK AutoApply
          <span className="rounded-md bg-amber-300/10 px-2 py-1 font-mono text-xs text-amber-300">v{snapshot.version}</span>
        </div>
        <nav aria-label="Product links" className="flex gap-5 text-sm text-slate-300">
          <a className="hover:text-white" href="https://mk-careers.vercel.app/">Careers</a>
          <a className="hover:text-white" href="https://mk-knight23.github.io/mk-gmail-handler/">Gmail Handler</a>
          <a className="inline-flex items-center gap-1 text-sky-300" href={snapshot.repositoryUrl}>GitHub <ArrowUpRight size={15}/></a>
        </nav>
      </div>
    </header>
    <main className="mx-auto max-w-6xl px-4 py-8 sm:px-8 sm:py-10">
      <div className="flex flex-wrap items-end justify-between gap-5">
        <div>
          <p className="flex items-center gap-2 text-sm text-sky-300"><BarChart3 size={17}/>Public activity report</p>
          <h1 className="my-2 text-3xl font-semibold tracking-tight sm:text-4xl">Application activity</h1>
          <p className={muted}>{date(dates[0], true)} – {date(dates.at(-1), true)} · {n(dates.length)} active days</p>
        </div>
        {snapshot.candidates && <div className="inline-flex rounded-xl border border-slate-700 bg-slate-900 p-1" role="group" aria-label="Ledger">
          {['history','candidates'].map(key => <button type="button" key={key} aria-pressed={scope === key}
            onClick={() => setScope(key)} className={'cursor-pointer rounded-lg px-3 py-2 text-sm font-medium ' + (scope === key ? 'bg-amber-300 text-slate-950' : 'text-slate-300 hover:text-white')}>
            {key === 'history' ? 'Operating' : 'Candidates'} · {n(snapshot[key].totals.submitted)}
          </button>)}
        </div>}
      </div>
      <p className={muted + ' mt-4'}>Counts reflect recorded submissions. Employer receipt is unverified.
        {snapshot.candidates && <> The two ledgers share {n(snapshot.sharedUrls)} submitted URLs, so their totals are shown separately.</>}</p>
      <nav className="my-6 flex flex-wrap gap-x-4 border-b border-slate-800 sm:gap-x-8" aria-label="Report views">
        {tabs.map(([label,Icon]) => <button key={label} type="button" onClick={() => setTab(label)} aria-pressed={tab === label}
          className={'flex cursor-pointer items-center gap-2 border-b-2 py-3 text-sm font-medium ' + (tab === label ? 'border-amber-300 text-amber-300' : 'border-transparent text-slate-400 hover:text-white')}>
          <Icon size={16}/>{label}
        </button>)}
      </nav>
      {tab === 'Overview' && <Totals key={scope} data={data} scope={scope} onSelect={setTab}/>}
      {(tab === 'Daily activity' || tab === 'Platforms') && <Table data={data} scope={scope} byDay={tab === 'Daily activity'}/>}
      {tab === 'Methodology' && <Methodology/>}
      <footer className="mt-8 flex items-center gap-2 border-t border-slate-800 pt-5 text-xs text-slate-400">
        <Database size={14}/> Aggregate snapshot · {new Date(snapshot.generatedAt).toLocaleString('en-GB', { timeZone: 'UTC' })} UTC
      </footer>
    </main>
  </div>
}
