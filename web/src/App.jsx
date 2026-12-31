import { useCallback, useEffect, useState } from 'react'
import {
  LayoutDashboard,
  Layers,
  GitBranch,
  Table2,
  BrainCircuit,
  Cpu,
  RefreshCw,
  TerminalSquare,
  Radio,
  Activity,
} from 'lucide-react'
import PublicReport from './components/PublicReport'
import staticSnapshot from './data/snapshot.json'
import OverviewSection from './components/OverviewSection'
import PlatformsSection from './components/PlatformsSection'
import ArchitectureSection from './components/ArchitectureSection'
import LedgerSection from './components/LedgerSection'
import KnowledgeSection from './components/KnowledgeSection'
import SessionSection from './components/SessionSection'
import BrowserIntelSection from './components/BrowserIntelSection'

const TABS = [
  { id: 'session', label: 'Today', icon: Activity },
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'platforms', label: 'Platforms', icon: Layers },
  { id: 'architecture', label: 'Architecture', icon: GitBranch },
  { id: 'browser-intel', label: 'Browser Intel', icon: Cpu },
  { id: 'ledger', label: 'Applications Log', icon: Table2 },
  { id: 'knowledge', label: 'Q&A & Config', icon: BrainCircuit },
]

export default function App() {
  const [activeTab, setActiveTab] = useState('session')
  const [data, setData] = useState(staticSnapshot)
  const [liveMode, setLiveMode] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [stale, setStale] = useState(false)
  // Browser Intelligence is private-dashboard data; hide the tab on the public static snapshot.
  const visibleTabs = TABS.filter((tab) => tab.id !== 'browser-intel' || Boolean(data.browserIntelligence))

  const syncFromLiveServer = useCallback(async (signal, { initial = false } = {}) => {
    setRefreshing(true)
    try {
      const res = await fetch('/api/overview', { signal, cache: 'no-store' })
      if (res.status === 401 || res.status === 403) {
        setData(staticSnapshot)
        setLiveMode(false)
        setStale(false)
        setActiveTab('session')
        return
      }
      if (!res.ok) throw new Error('Overview unavailable')
      const fresh = await res.json()
      if (!fresh?.totals || !Number.isFinite(fresh.totals.loggedEvents)) throw new Error('Invalid overview')
      if (signal?.aborted) return
      setData(fresh)
      setLiveMode(true)
      setStale(false)
    } catch {
      if (signal?.aborted) return
      if (initial) {
        // First load with no live data yet: fall back to the bundled snapshot.
        setData(staticSnapshot)
        setLiveMode(false)
        setActiveTab((tab) => (tab === 'browser-intel' ? 'session' : tab))
      } else {
        // A failed refresh must not throw away good live data — keep it and flag it stale.
        setStale(true)
      }
    } finally {
      if (!signal?.aborted) setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const timer = setTimeout(() => syncFromLiveServer(controller.signal, { initial: true }), 0)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [syncFromLiveServer])

  if (!liveMode && staticSnapshot.history) return (
    <>
      <div className="bg-slate-900 px-5 py-3 text-center text-sm text-white">
        <a className="text-amber-300 underline" href="/login">Operator sign in</a>
        {' · '}The public report is available below.
      </div>
      <PublicReport />
    </>
  )

  return (
    <div className="min-h-screen bg-[#060B18] bg-console-grid text-slate-100">
      {/* Top Sticky Console Bar */}
      <header className="sticky top-0 z-40 border-b border-slate-800/80 bg-[#060B18]/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-amber-400/40 bg-amber-400/15 text-amber-300">
              <TerminalSquare className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="font-bold tracking-tight text-white">MK AutoApply</span>
                <span className="rounded bg-amber-400/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-200">
                  v{data.version || staticSnapshot.version}
                </span>
              </div>
              <p className="font-mono text-[11px] text-slate-400">
                Snapshot {data.generatedAt?.replace('T', ' ')}
              </p>
            </div>
          </div>

          <nav aria-label="Primary sections" className="flex flex-wrap items-center gap-1.5">
            {visibleTabs.map((tab) => {
              const Icon = tab.icon
              const active = activeTab === tab.id
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`cursor-pointer inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium transition ${
                    active
                      ? 'bg-gradient-to-r from-amber-400 to-amber-300 text-slate-950 shadow-md shadow-amber-500/25'
                      : 'text-slate-300 hover:bg-slate-900 hover:text-white'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{tab.label}</span>
                </button>
              )
            })}
          </nav>

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-mono text-[11px] ${
                stale
                  ? 'border-amber-400/40 bg-amber-400/10 text-amber-300'
                  : liveMode
                    ? 'border-sky-400/30 bg-sky-400/10 text-sky-300'
                    : 'border-slate-700 bg-slate-900 text-slate-400'
              }`}
              title={
                stale
                  ? 'Last refresh failed — showing the most recent live data'
                  : liveMode
                    ? 'Reading directly from applications.csv via API'
                    : 'Viewing compiled JSON snapshot'
              }
            >
              <Radio className="h-3 w-3" aria-hidden="true" />
              {stale ? 'STALE' : liveMode ? 'LIVE CSV API' : 'SNAPSHOT'}
            </span>
            <button
              type="button"
              onClick={() => syncFromLiveServer()}
              disabled={refreshing}
              aria-label="Refresh telemetry from local API"
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-[11px] text-slate-200 transition hover:border-amber-400 hover:text-white disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${refreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
              Sync
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
        <p role="status" className="mb-4 text-sm text-amber-300">
          {stale
            ? 'Last refresh failed · showing the most recent live data'
            : liveMode
              ? 'Local workspace'
              : 'Archived snapshot · No live connection'}
          {' · '}Unknown outcomes {data.totals.submissionUnknown ?? 'unavailable'}
          {' · '}Needs review {data.totals.needsReview ?? 'unavailable'}
        </p>
        {activeTab === 'session' && <SessionSection report={data.sessionReport} />}
        {activeTab === 'overview' && <OverviewSection data={data} onNavigate={setActiveTab} />}
        {activeTab === 'platforms' && (
          <PlatformsSection platforms={data.platforms} atsBreakdown={data.atsBreakdown} />
        )}
        {activeTab === 'architecture' && (
          <ArchitectureSection evolutionStages={data.evolutionStages} repoInventory={data.repoInventory} />
        )}
        {activeTab === 'browser-intel' && data.browserIntelligence && (
          <BrowserIntelSection intel={data.browserIntelligence} onRefresh={syncFromLiveServer} />
        )}
        {activeTab === 'ledger' && (
          <LedgerSection
            recentApplications={data.recentApplications}
            liveMode={liveMode}
            daily={data.daily}
          />
        )}
        {activeTab === 'knowledge' && (
          <KnowledgeSection
            answers={data.answers}
            profile={data.profile}
            configHighlights={data.configHighlights}
            topUnknown={data.topUnknown}
          />
        )}
      </main>

      <footer className="mt-12 border-t border-slate-800/80 bg-[#060B18]/80 py-6">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-center justify-between gap-4 text-xs text-slate-500">
            <div>
              MK AutoApply v{data.version || staticSnapshot.version} — AI-Powered Job Application Automation ·
              {liveMode ? 'Local workspace' : 'Archived snapshot'} · {data.generatedAt || 'Date unavailable'}
            </div>
            <div className="flex items-center gap-4 font-mono">
              {data.repositoryUrl && (
                <a href={data.repositoryUrl} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-amber-300">
                  Repository
                </a>
              )}
              {data.profile?.website && (
                <a href={data.profile.website} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-amber-300">
                  Portfolio
                </a>
              )}
              {data.profile?.github && (
                <a href={data.profile.github} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-amber-300">
                  GitHub
                </a>
              )}
              {data.profile?.linkedin && (
                <a href={data.profile.linkedin} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-amber-300">
                  LinkedIn
                </a>
              )}
            </div>
          </div>
          {Array.isArray(data.releaseHistory) && data.releaseHistory.length > 0 && (
            <div className="mt-4 border-t border-slate-800/70 pt-3">
              <p className="font-mono text-[10px] uppercase tracking-wider text-slate-500">Release history</p>
              <ul className="mt-1.5 flex flex-wrap gap-x-5 gap-y-1 font-mono text-[11px] text-slate-400">
                {data.releaseHistory.slice(0, 6).map((r) => (
                  <li key={r.version} className="inline-flex items-center gap-1.5">
                    <span className="rounded bg-amber-400/10 px-1.5 py-0.5 text-amber-200">v{r.version}</span>
                    {r.date && <span className="text-slate-500">{r.date}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </footer>
    </div>
  )
}
