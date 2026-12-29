import { useEffect, useMemo, useState } from 'react'
import { Search, Download, ExternalLink, Filter } from 'lucide-react'

const STATUS_BADGE = {
  submitted: 'border-sky-400/30 bg-sky-400/10 text-sky-300',
  skipped: 'border-slate-700 bg-slate-900 text-slate-300',
  failed: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
  blocked: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
  submission_unknown: 'border-orange-400/30 bg-orange-400/10 text-orange-300',
  needs_review: 'border-purple-400/30 bg-purple-400/10 text-purple-300',
  dry_run: 'border-amber-400/30 bg-amber-400/10 text-amber-200',
}

export default function LedgerSection({ recentApplications = [], liveMode = false, daily = [] }) {
  const [platform, setPlatform] = useState('all')
  const [status, setStatus] = useState('submitted')
  const [day, setDay] = useState('all')
  const [query, setQuery] = useState('')
  const [liveRows, setLiveRows] = useState(null)
  const [liveTotal, setLiveTotal] = useState(0)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!liveMode) {
      return
    }
    let cancelled = false
    const timer = setTimeout(async () => {
      setLoading(true)
      try {
        const params = new URLSearchParams({
          platform,
          status,
          day,
          q: query,
          limit: '120',
        })
        const res = await fetch(`/api/applications?${params.toString()}`)
        if (!res.ok) throw new Error()
        if (!cancelled) {
          const body = await res.json()
          if (cancelled) return
          if (!Array.isArray(body.rows)) throw new Error()
          setLiveRows(body.rows)
          setLiveTotal(body.total || 0)
        }
      } catch {
        if (!cancelled) setLiveRows(null)
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 150)

    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [liveMode, platform, status, day, query])

  const filteredLocal = useMemo(() => {
    const q = query.trim().toLowerCase()
    return recentApplications.filter((row) => {
      if (platform !== 'all' && row.platform !== platform) return false
      if (status !== 'all' && row.status !== status) return false
      if (day !== 'all' && row.day !== day) return false
      if (q && !`${row.title} ${row.company} ${row.reason} ${row.platform}`.toLowerCase().includes(q)) {
        return false
      }
      return true
    })
  }, [recentApplications, platform, status, day, query])

  const rows = liveMode && liveRows !== null ? liveRows : filteredLocal
  const totalCount = liveMode && liveRows !== null ? liveTotal : filteredLocal.length

  const downloadFilteredCsv = () => {
    const header = ['timestamp', 'platform', 'status', 'title', 'company', 'reason', 'url']
    const esc = (v) => `"${String(v || '').replace(/"/g, '""')}"`
    const csvBody = [header.join(','), ...rows.map((r) => header.map((k) => esc(r[k])).join(','))].join('\n')
    const blob = new Blob([csvBody], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `mk-autoapply-${platform}-${status}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-white">Applications Telemetry Ledger</h2>
          <p className="mt-1 text-sm text-slate-400">
            {liveMode
              ? (liveRows === null ? 'Full query unavailable. Showing recent workspace rows.' : 'Local workspace ledger')
              : 'Showing recent representative sample from compiled snapshot. Run scripts/web/web_server.py for full ledger query.'}
          </p>
        </div>

        <button
          type="button"
          onClick={downloadFilteredCsv}
          className="cursor-pointer inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-200 transition hover:border-amber-400 hover:text-white"
        >
          <Download className="h-3.5 w-3.5 text-amber-300" aria-hidden="true" />
          Export Visible CSV ({rows.length})
        </button>
      </div>

      {/* Filters Bar */}
      <div className="grid gap-3 rounded-2xl border border-slate-800 bg-[#0C1930]/90 p-4 sm:grid-cols-2 lg:grid-cols-12">
        <div className="relative lg:col-span-5">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search job title, company, or skip reason..."
            aria-label="Search job title, company, or reason"
            className="w-full rounded-xl border border-slate-800 bg-slate-950 py-2 pl-9 pr-3 text-sm text-slate-100 placeholder:text-slate-500 focus:border-amber-400"
          />
        </div>

        <div className="lg:col-span-2">
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value)}
            aria-label="Filter by platform"
            className="cursor-pointer w-full rounded-xl border border-slate-800 bg-slate-950 px-3 py-2 text-sm text-slate-200"
          >
            <option value="all">All Platforms</option>
            <option value="ziprecruiter">ZipRecruiter</option>
            <option value="mygreenhouse">MyGreenhouse</option>
            <option value="wellfound">Wellfound</option>
            <option value="ats">Direct ATS</option>
            <option value="indeed">Indeed</option>
            <option value="dice">Dice</option>
            <option value="builtin">BuiltIn</option>
          </select>
        </div>

        <div className="lg:col-span-2">
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            aria-label="Filter by application status"
            className="cursor-pointer w-full rounded-xl border border-slate-800 bg-slate-950 px-3 py-2 text-sm text-slate-200"
          >
            <option value="all">All Statuses</option>
            <option value="submitted">Submitted</option>
            <option value="skipped">Skipped</option>
            <option value="failed">Failed</option>
            <option value="submission_unknown">Unknown Outcome</option>
            <option value="needs_review">Needs Review</option>
            <option value="dry_run">Dry Run</option>
          </select>
        </div>

        <div className="lg:col-span-2">
          <select
            value={day}
            onChange={(e) => setDay(e.target.value)}
            aria-label="Filter by date"
            className="cursor-pointer w-full rounded-xl border border-slate-800 bg-slate-950 px-3 py-2 text-sm text-slate-200"
          >
            <option value="all">All Dates</option>
            {daily.map((d) => (
              <option key={d.date} value={d.date}>
                {d.date}
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center justify-end gap-1.5 font-mono text-xs text-slate-400 lg:col-span-1">
          <Filter className="h-3.5 w-3.5 text-amber-300" aria-hidden="true" />
          <span className="tabular-nums">{loading ? '...' : totalCount.toLocaleString()}</span>
        </div>
      </div>

      {/* Table */}
      <div className="overflow-hidden rounded-2xl border border-slate-800 bg-[#0C1930]/90">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-800 text-left text-sm">
            <thead className="bg-slate-950/90 font-mono text-xs uppercase tracking-wider text-slate-400">
              <tr>
                <th className="px-4 py-3">Timestamp</th>
                <th className="px-4 py-3">Platform</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Role &amp; Company</th>
                <th className="px-4 py-3">Reason / Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {rows.slice(0, 100).map((row, idx) => (
                <tr key={`${row.timestamp}-${row.job_id}-${idx}`} className="transition hover:bg-slate-900/50">
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-400 tabular-nums">
                    {(row.timestamp || row.day || '').replace('T', ' ')}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs uppercase text-amber-200">
                    {row.platform}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <span
                      className={`inline-flex rounded-md border px-2 py-0.5 font-mono text-[11px] font-medium ${
                        STATUS_BADGE[row.status] || STATUS_BADGE.skipped
                      }`}
                    >
                      {row.status}
                    </span>
                  </td>
                  <td className="max-w-md px-4 py-3">
                    <div className="flex items-start gap-1.5">
                      <div className="min-w-0">
                        <div className="truncate font-medium text-white" title={row.title}>
                          {row.title || 'Untitled Role'}
                        </div>
                        <div className="truncate text-xs text-slate-400">{row.company || 'Company Unspecified'}</div>
                      </div>
                      {row.url && (
                        <a
                          href={row.url}
                          target="_blank"
                          rel="noreferrer"
                          aria-label={`Open listing for ${row.title}`}
                          className="mt-0.5 shrink-0 text-slate-500 transition hover:text-amber-300"
                        >
                          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                        </a>
                      )}
                    </div>
                  </td>
                  <td className="max-w-xs px-4 py-3 font-mono text-xs text-slate-400">
                    <div className="line-clamp-2" title={row.reason}>
                      {row.reason || '—'}
                    </div>
                  </td>
                </tr>
              ))}
              {rows.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-12 text-center text-sm text-slate-400">
                    No matching applications found for the selected filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
