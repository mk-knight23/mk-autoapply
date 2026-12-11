import React, { useState } from 'react'
import { GitBranch, ArrowRight, FolderTree, FileCode2, BookOpen, Puzzle, Terminal } from 'lucide-react'

const PIPELINE_STEPS = [
  {
    step: '1. Ingestion',
    title: 'Multi-Source Job Feeds',
    detail: 'Public Greenhouse / Lever / Ashby JSON feeds + Wellfound GraphQL + Split-pane search pages',
    tag: 'scrape_ats_boards.py',
  },
  {
    step: '2. State & Lock',
    title: 'Thread-Safe Dedupe',
    detail: 'Dual-key sha1(title|company) + atomic tempfile QueueState lock preventing duplicates',
    tag: 'queue_state.py',
  },
  {
    step: '3. Browser CDP',
    title: 'Parallel Tab Contexts',
    detail: 'Single persistent Chrome 127.0.0.1:9222 isolating platforms by tab_domain / new_tab',
    tag: 'browser.py',
  },
  {
    step: '4. Q&A + Fill',
    title: '3-Tier Form Resolution',
    detail: 'Exact -> difflib >0.85 -> Intent Regex across 204 zero-blank rules & custom widgets',
    tag: 'answers.py + form_filler.py',
  },
  {
    step: '5. Safety Gate',
    title: 'Visible Guard & Telemetry',
    detail: 'Halt immediately on visible CAPTCHA/Cloudflare; log to CSV & capture ATS overflow links',
    tag: 'throttle.py + logger.py',
  },
]

export default function ArchitectureSection({ evolutionStages = [], repoInventory = {} }) {
  const [activeStage, setActiveStage] = useState(evolutionStages[0]?.stage || '01')

  return (
    <div className="space-y-8">
      <div>
        <h2 className="text-2xl font-bold text-white">Architecture &amp; Engineering Evolution</h2>
        <p className="mt-1 text-sm text-slate-400">
          How an unstable early script evolved into a concurrent multi-platform engine executing inside one persistent Chrome session.
        </p>
      </div>

      {/* Execution Pipeline Diagram */}
      <section className="rounded-3xl border border-slate-800 bg-[#0B1120]/90 p-6">
        <div className="mb-5 flex items-center gap-2">
          <GitBranch className="h-5 w-5 text-blue-400" aria-hidden="true" />
          <h3 className="text-lg font-semibold text-white">End-to-End Execution Pipeline</h3>
        </div>
        <div className="grid gap-3 md:grid-cols-5">
          {PIPELINE_STEPS.map((node, idx) => (
            <div key={node.step} className="relative flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-950/80 p-4">
              <div>
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[11px] font-semibold uppercase text-blue-400">{node.step}</span>
                  {idx < PIPELINE_STEPS.length - 1 && (
                    <ArrowRight className="hidden h-4 w-4 text-slate-600 md:block" aria-hidden="true" />
                  )}
                </div>
                <div className="mt-2 font-semibold text-white">{node.title}</div>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">{node.detail}</p>
              </div>
              <div className="mt-3 pt-2 border-t border-slate-800/80 font-mono text-[11px] text-cyan-300">
                {node.tag}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* 5-Stage Evolution Timeline */}
      <section className="rounded-3xl border border-slate-800 bg-[#0B1120]/90 p-6">
        <h3 className="mb-4 text-lg font-semibold text-white">5-Stage Breakthrough Playbook</h3>
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="space-y-2 lg:col-span-5">
            {evolutionStages.map((item) => {
              const selected = item.stage === activeStage
              return (
                <button
                  key={item.stage}
                  type="button"
                  onClick={() => setActiveStage(item.stage)}
                  className={`cursor-pointer flex w-full items-center gap-3 rounded-xl border px-4 py-3 text-left transition ${
                    selected
                      ? 'border-blue-500 bg-blue-950/40 text-white'
                      : 'border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700'
                  }`}
                >
                  <span className="font-mono text-sm font-bold text-blue-400">{item.stage}</span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-semibold">{item.title}</div>
                    <div className="truncate font-mono text-[11px] text-slate-400">{item.module}</div>
                  </div>
                </button>
              )
            })}
          </div>

          <div className="lg:col-span-7">
            {evolutionStages
              .filter((s) => s.stage === activeStage)
              .map((stage) => (
                <div key={stage.stage} className="h-full rounded-2xl border border-slate-800 bg-slate-950/80 p-6 space-y-5">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-4">
                    <div>
                      <span className="font-mono text-xs uppercase tracking-wider text-blue-400">
                        Stage {stage.stage}
                      </span>
                      <h4 className="mt-1 text-xl font-bold text-white">{stage.title}</h4>
                    </div>
                    <code className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1 font-mono text-xs text-cyan-300">
                      {stage.module}
                    </code>
                  </div>

                  <div className="space-y-4">
                    <div className="rounded-xl border border-amber-500/20 bg-amber-500/5 p-4">
                      <div className="font-mono text-xs uppercase tracking-wider text-amber-400">
                        Anti-Pattern / Bottleneck Hit
                      </div>
                      <p className="mt-1.5 text-sm leading-relaxed text-slate-200">{stage.problem}</p>
                    </div>
                    <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-4">
                      <div className="font-mono text-xs uppercase tracking-wider text-emerald-400">
                        Proven Engineering Solution
                      </div>
                      <p className="mt-1.5 text-sm leading-relaxed text-slate-200">{stage.solution}</p>
                    </div>
                  </div>
                </div>
              ))}
          </div>
        </div>
      </section>

      {/* Repository Inventory */}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <InventoryCard icon={FolderTree} title="core/common/" items={repoInventory.coreCommon || []} color="text-blue-400" />
        <InventoryCard icon={FileCode2} title="core/platforms/" items={repoInventory.platforms || []} color="text-emerald-400" />
        <InventoryCard icon={Terminal} title="scripts/" items={repoInventory.scripts || []} color="text-amber-400" />
        <InventoryCard
          icon={BookOpen}
          title="docs/ & extension/"
          items={[...(repoInventory.docs || []), ...(repoInventory.extensionFiles || []).map((f) => `ext/${f}`)]}
          color="text-cyan-400"
        />
      </section>
    </div>
  )
}

function InventoryCard({ icon: Icon, title, items, color }) {
  return (
    <div className="rounded-2xl border border-slate-800/90 bg-[#0B1120]/90 p-5">
      <div className="mb-3 flex items-center gap-2">
        <Icon className={`h-4 w-4 ${color}`} aria-hidden="true" />
        <h3 className="font-mono text-sm font-semibold text-white">{title}</h3>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {items.map((item) => (
          <span
            key={item}
            className="rounded-md border border-slate-800 bg-slate-950 px-2 py-1 font-mono text-[11px] text-slate-300"
          >
            {item}
          </span>
        ))}
      </div>
    </div>
  )
}
