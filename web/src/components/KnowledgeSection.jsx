import React, { useMemo, useState } from 'react'
import { Search, BrainCircuit, FileCheck2, Globe2, Award, HelpCircle } from 'lucide-react'

export default function KnowledgeSection({ answers = [], profile = {}, configHighlights = {}, topUnknown = [] }) {
  const [qaQuery, setQaQuery] = useState('')

  const filteredAnswers = useMemo(() => {
    const q = qaQuery.trim().toLowerCase()
    if (!q) return answers
    return answers.filter(
      (item) => item.question.toLowerCase().includes(q) || item.answer.toLowerCase().includes(q)
    )
  }, [answers, qaQuery])

  return (
    <div className="space-y-8">
      <div>
        <h2 className="text-2xl font-bold text-white">Q&amp;A Intelligence, Profile &amp; Targeting</h2>
        <p className="mt-1 text-sm text-slate-400">
          Zero-blank answer bank (<code className="font-mono text-blue-300">answers.json</code>), mirrored to Chrome extension &amp; driven by 3-tier exact / fuzzy / regex resolution.
        </p>
      </div>

      {/* Candidate Identity & Resume Variants */}
      <section className="grid gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-800 bg-[#0B1120]/90 p-6 lg:col-span-6 space-y-4">
          <div className="flex items-center gap-2">
            <Globe2 className="h-5 w-5 text-blue-400" aria-hidden="true" />
            <h3 className="text-lg font-semibold text-white">Candidate Identity &amp; Market Matrix</h3>
          </div>
          <div>
            <div className="text-xl font-bold text-white">{profile.fullName}</div>
            <p className="mt-1 text-sm text-blue-300">{profile.headline}</p>
            <p className="mt-2 font-mono text-xs text-slate-400">
              {profile.yearsOfExperience}+ Years Experience · Prev: {profile.previousCompany} · {profile.workPreference} ({profile.country})
            </p>
          </div>

          <div>
            <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">Target Markets</div>
            <div className="flex flex-wrap gap-1.5">
              {(profile.targetMarkets || []).map((m) => (
                <span key={m} className="rounded-md border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-200">
                  {m}
                </span>
              ))}
            </div>
          </div>

          <div>
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
              <Award className="h-3.5 w-3.5 text-amber-400" aria-hidden="true" />
              Certifications &amp; Public Profiles
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(profile.certifications || []).map((cert) => (
                <span key={cert} className="rounded-md border border-amber-500/20 bg-amber-500/5 px-2.5 py-1 text-xs text-amber-200">
                  {cert}
                </span>
              ))}
            </div>
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-[#0B1120]/90 p-6 lg:col-span-6 space-y-5">
          <div className="flex items-center gap-2">
            <FileCheck2 className="h-5 w-5 text-emerald-400" aria-hidden="true" />
            <h3 className="text-lg font-semibold text-white">Resume Tracks &amp; Search Coverage</h3>
          </div>

          <div>
            <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Sorted November 2026 Resume Variants
            </div>
            <div className="flex flex-wrap gap-2">
              {(profile.resumeVariants || []).map((variant) => (
                <span key={variant} className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-xs text-emerald-300">
                  {variant}
                </span>
              ))}
            </div>
          </div>

          <div>
            <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              ZipRecruiter Active AI Queries ({(configHighlights.ziprecruiterQueries || []).length})
            </div>
            <div className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto pr-1">
              {(configHighlights.ziprecruiterQueries || []).slice(0, 22).map((q) => (
                <span key={q} className="rounded-md border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                  {q}
                </span>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 pt-1 font-mono text-xs">
            <div className="rounded-xl border border-slate-800 bg-slate-950 p-3">
              <div className="text-slate-400">Configured ATS Boards</div>
              <div className="mt-1 text-lg font-bold text-cyan-300 tabular-nums">{configHighlights.atsBoardsCount || 0} Slugs</div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950 p-3">
              <div className="text-slate-400">Daily Safety Cap</div>
              <div className="mt-1 text-lg font-bold text-blue-300 tabular-nums">{configHighlights.maxPerDay || 1000}/day</div>
            </div>
          </div>
        </div>
      </section>

      {/* Searchable 204-Entry Q&A Bank + Unknown Triage */}
      <section className="grid gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-800 bg-[#0B1120]/90 p-6 lg:col-span-8 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <BrainCircuit className="h-5 w-5 text-blue-400" aria-hidden="true" />
              <h3 className="text-lg font-semibold text-white">
                Clean Answer Bank ({answers.length} Entries, 0 Blanks)
              </h3>
            </div>
            <div className="relative w-full sm:w-72">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
              <input
                type="text"
                value={qaQuery}
                onChange={(e) => setQaQuery(e.target.value)}
                placeholder="Filter questions or answers..."
                aria-label="Filter Q&A entries"
                className="w-full rounded-xl border border-slate-800 bg-slate-950 py-1.5 pl-9 pr-3 text-xs text-slate-100 placeholder:text-slate-500"
              />
            </div>
          </div>

          <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
            {filteredAnswers.slice(0, 80).map((item, idx) => (
              <div key={idx} className="grid gap-2 rounded-xl border border-slate-800/80 bg-slate-950/70 p-3 sm:grid-cols-12 sm:items-center">
                <div className="text-xs font-medium text-slate-300 sm:col-span-7">{item.question}</div>
                <div className="font-mono text-xs text-emerald-300 sm:col-span-5 sm:text-right break-words">
                  {item.answer}
                </div>
              </div>
            ))}
            {filteredAnswers.length === 0 && (
              <p className="py-6 text-center text-sm text-slate-400">No Q&amp;A entries match "{qaQuery}".</p>
            )}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-[#0B1120]/90 p-6 lg:col-span-4 space-y-4">
          <div className="flex items-center gap-2">
            <HelpCircle className="h-5 w-5 text-amber-400" aria-hidden="true" />
            <h3 className="text-base font-semibold text-white">Unknown Question Triage Log</h3>
          </div>
          <p className="text-xs leading-relaxed text-slate-400">
            Prompts that fail exact, fuzzy, and intent matchers never pollute <code className="font-mono text-slate-200">answers.json</code> with blanks—they route cleanly into <code className="font-mono text-amber-300">logs/unknown_questions.json</code> for human review.
          </p>
          <div className="space-y-2">
            {topUnknown.slice(0, 8).map((u, i) => (
              <div key={i} className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs text-slate-300">
                <div className="line-clamp-2">{u.question}</div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  )
}
