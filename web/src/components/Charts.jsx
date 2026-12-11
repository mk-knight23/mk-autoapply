import React, { useState } from 'react'

export function HourlyVelocityChart({ hourly = [] }) {
  const [hoveredIdx, setHoveredIdx] = useState(null)

  const activeHours = hourly.filter((h) => h.submitted + h.skipped + h.failed > 0)
  if (activeHours.length === 0) {
    return (
      <div className="flex h-56 items-center justify-center rounded-xl border border-slate-800/80 bg-slate-950/60 text-sm text-slate-400">
        No hourly application telemetry recorded yet.
      </div>
    )
  }

  const maxSubmitted = Math.max(...activeHours.map((h) => h.submitted), 1)
  const maxSkipped = Math.max(...activeHours.map((h) => h.skipped), 1)
  const maxY = Math.max(maxSubmitted, Math.ceil(maxSkipped * 0.45))

  const width = 760
  const height = 220
  const padL = 44
  const padR = 16
  const padT = 18
  const padB = 34
  const plotW = width - padL - padR
  const plotH = height - padT - padB
  const stepX = plotW / activeHours.length
  const barW = Math.max(10, Math.min(28, stepX * 0.62))

  const focused = hoveredIdx !== null ? activeHours[hoveredIdx] : null

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-4 text-slate-300">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-blue-500" aria-hidden="true" />
            Submitted (exact count)
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-slate-600" aria-hidden="true" />
            Skipped (scaled bar)
          </span>
        </div>
        <div className="font-mono text-slate-400 tabular-nums">
          {focused ? (
            <span className="text-blue-300">
              {focused.hour.replace('T', ' ')}: <strong className="text-emerald-400">{focused.submitted} sent</strong> / {focused.skipped} skipped / {focused.failed} failed
            </span>
          ) : (
            <span>Hover or focus a bar for exact hourly velocity</span>
          )}
        </div>
      </div>

      <div className="overflow-x-auto">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-56 w-full min-w-[540px]"
          role="img"
          aria-label="Hourly submitted and skipped job application throughput chart"
        >
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padT + plotH * (1 - t)
            const val = Math.round(maxY * t)
            return (
              <g key={t}>
                <line
                  x1={padL}
                  y1={y}
                  x2={width - padR}
                  y2={y}
                  stroke="rgba(148, 163, 184, 0.12)"
                  strokeDasharray="3 3"
                />
                <text
                  x={padL - 8}
                  y={y + 4}
                  textAnchor="end"
                  className="fill-slate-500 font-mono text-[10px]"
                >
                  {val}
                </text>
              </g>
            )
          })}

          {activeHours.map((item, idx) => {
            const xCenter = padL + idx * stepX + stepX / 2
            const subH = Math.max(3, (item.submitted / maxY) * plotH)
            const skipScaled = Math.min(maxY, item.skipped * 0.45)
            const skipH = Math.max(2, (skipScaled / maxY) * plotH)
            const isHovered = hoveredIdx === idx
            const label = item.hour.slice(5, 13).replace('T', ' ') + 'h'

            return (
              <g
                key={item.hour}
                tabIndex={0}
                role="button"
                aria-label={`${item.hour}: ${item.submitted} submitted, ${item.skipped} skipped, ${item.failed} failed`}
                className="cursor-pointer focus:outline-none"
                onMouseEnter={() => setHoveredIdx(idx)}
                onMouseLeave={() => setHoveredIdx(null)}
                onFocus={() => setHoveredIdx(idx)}
                onBlur={() => setHoveredIdx(null)}
              >
                <rect
                  x={xCenter - stepX / 2}
                  y={padT}
                  width={stepX}
                  height={plotH}
                  fill={isHovered ? 'rgba(59, 130, 246, 0.08)' : 'transparent'}
                  rx="4"
                />
                {/* Skipped backdrop bar */}
                <rect
                  x={xCenter - barW / 2}
                  y={padT + plotH - skipH}
                  width={barW}
                  height={skipH}
                  rx="3"
                  fill={isHovered ? '#475569' : '#334155'}
                  opacity="0.55"
                />
                {/* Submitted foreground bar */}
                <rect
                  x={xCenter - barW / 2 + 2}
                  y={padT + plotH - subH}
                  width={Math.max(6, barW - 4)}
                  height={subH}
                  rx="3"
                  fill={isHovered ? '#60A5FA' : '#2563EB'}
                />
                {item.submitted >= 60 && (
                  <text
                    x={xCenter}
                    y={Math.max(12, padT + plotH - subH - 5)}
                    textAnchor="middle"
                    className="fill-blue-200 font-mono text-[10px] font-semibold"
                  >
                    {item.submitted}
                  </text>
                )}
                {(idx % 2 === 0 || activeHours.length <= 12) && (
                  <text
                    x={xCenter}
                    y={height - 10}
                    textAnchor="middle"
                    className="fill-slate-400 font-mono text-[9.5px]"
                  >
                    {label}
                  </text>
                )}
              </g>
            )
          })}
        </svg>
      </div>
    </div>
  )
}

export function PlatformShareBars({ platforms = [], totalSubmitted = 1 }) {
  return (
    <div className="space-y-3.5">
      {platforms.map((plat) => {
        const sub = plat.counts?.submitted || 0
        const skip = plat.counts?.skipped || 0
        const fail = plat.counts?.failed || 0
        const dry = plat.counts?.dry_run || 0
        const share = totalSubmitted > 0 ? ((sub / totalSubmitted) * 100).toFixed(1) : '0.0'
        const widthPct = Math.max(sub > 0 ? 4 : 0, (sub / Math.max(totalSubmitted, 1)) * 100)

        return (
          <div key={plat.id} className="rounded-xl border border-slate-800/80 bg-slate-950/60 p-3.5">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-semibold text-slate-100">{plat.name}</span>
                <span className="rounded-md border border-slate-700/80 bg-slate-900 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                  {plat.mode}
                </span>
              </div>
              <div className="flex items-center gap-3 font-mono text-xs tabular-nums">
                <span className="text-emerald-400 font-semibold">{sub.toLocaleString()} sent ({share}%)</span>
                <span className="text-slate-400">{skip.toLocaleString()} skip</span>
                {fail > 0 && <span className="text-amber-400">{fail} fail</span>}
                {dry > 0 && <span className="text-blue-400">{dry} dry</span>}
              </div>
            </div>
            <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-900">
              <div
                className="h-full rounded-full bg-gradient-to-r from-blue-600 via-blue-500 to-cyan-400 transition-all duration-300"
                style={{ width: `${widthPct}%` }}
              />
            </div>
          </div>
        )
      })}
    </div>
  )
}
