import { useId, useMemo, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { cn } from '../lib/utils'
import { dictionary } from '../locales/dictionary'
import type { HistoryPoint, HistoryRange, Lang } from '../types/market'

const VIEW_WIDTH = 320
const VIEW_HEIGHT = 132
const PLOT_LEFT = 28
const PLOT_RIGHT = 314
const PLOT_TOP = 10
const PLOT_BOTTOM = 112

const RANGE_OPTIONS: {
  value: HistoryRange
  labelKey: 'range1d' | 'range1w' | 'rangeAll'
}[] = [
  { value: '1d', labelKey: 'range1d' },
  { value: '1w', labelKey: 'range1w' },
  { value: 'all', labelKey: 'rangeAll' },
]

interface ProbabilityChartProps {
  points: HistoryPoint[]
  loading: boolean
  error: boolean
  lang: Lang
  range: HistoryRange
  onRangeChange: (range: HistoryRange) => void
  nowMs: number
}

function formatPointTime(timestamp: string, lang: Lang): string {
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return timestamp
  return new Intl.DateTimeFormat(lang === 'am' ? 'am-ET' : 'en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone: 'Africa/Addis_Ababa',
  }).format(date)
}

export function ProbabilityChart({
  points,
  loading,
  error,
  lang,
  range,
  onRangeChange,
  nowMs,
}: ProbabilityChartProps) {
  const t = dictionary[lang]
  const headingId = `probability-chart-${useId().replace(/:/g, '')}`
  const gradientId = `probability-grad-${useId().replace(/:/g, '')}`
  const [activeIndex, setActiveIndex] = useState<number | null>(null)

  const series = useMemo(() => {
    return points
      .map((point) => ({ ...point, ms: Date.parse(point.timestamp) }))
      .filter((point) => Number.isFinite(point.ms))
      .sort((first, second) => first.ms - second.ms)
  }, [points])

  const firstMs = series[0]?.ms ?? nowMs
  const lastMs = series[series.length - 1]?.ms ?? nowMs
  const domainStart = firstMs
  const domainEnd = Math.max(lastMs, nowMs, domainStart + 1)
  const domainSpan = domainEnd - domainStart
  const xFor = (ms: number) =>
    PLOT_LEFT + ((ms - domainStart) / domainSpan) * (PLOT_RIGHT - PLOT_LEFT)
  const yFor = (percent: number) => {
    const clamped = Math.min(100, Math.max(0, percent))
    return PLOT_BOTTOM - (clamped / 100) * (PLOT_BOTTOM - PLOT_TOP)
  }

  const coords = series.map((point) => ({
    ...point,
    x: xFor(point.ms),
    y: yFor(point.yes_percent),
  }))
  const linePath = coords
    .map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x.toFixed(2)} ${point.y.toFixed(2)}`)
    .join(' ')
  const firstCoord = coords[0]
  const lastCoord = coords[coords.length - 1]
  const areaPath =
    firstCoord && lastCoord
      ? `${linePath} L ${lastCoord.x.toFixed(2)} ${PLOT_BOTTOM} L ${firstCoord.x.toFixed(2)} ${PLOT_BOTTOM} Z`
      : ''
  const nowX = Math.min(PLOT_RIGHT, Math.max(PLOT_LEFT, xFor(nowMs)))
  const currentPercent =
    series.length > 0 ? series[series.length - 1].yes_percent : null
  const activePoint =
    activeIndex !== null && activeIndex >= 0 ? (coords[activeIndex] ?? null) : null
  const nowLabelAnchor = nowX > PLOT_RIGHT - 28 ? 'end' : nowX < PLOT_LEFT + 28 ? 'start' : 'middle'

  function handlePointer(event: ReactPointerEvent<HTMLDivElement>) {
    if (coords.length === 0) return
    const rect = event.currentTarget.getBoundingClientRect()
    if (rect.width <= 0) return
    const pointerX = ((event.clientX - rect.left) / rect.width) * VIEW_WIDTH
    let bestIndex = 0
    let bestDistance = Number.POSITIVE_INFINITY
    coords.forEach((point, index) => {
      const distance = Math.abs(point.x - pointerX)
      if (distance < bestDistance) {
        bestDistance = distance
        bestIndex = index
      }
    })
    setActiveIndex(bestIndex)
  }

  function handlePointerLeave(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType !== 'touch') setActiveIndex(null)
  }

  const empty = !loading && !error && coords.length === 0

  return (
    <section
      aria-labelledby={headingId}
      className="rounded-card border border-line bg-inset p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="text-[12px] font-bold text-ink-2">
          {t.probabilityTitle}
        </h3>
        <div
          role="group"
          aria-label={t.probabilityRangeLabel}
          className="inline-flex rounded-chip border border-line bg-card p-0.5"
        >
          {RANGE_OPTIONS.map((option) => {
            const active = range === option.value
            return (
              <button
                key={option.value}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  setActiveIndex(null)
                  onRangeChange(option.value)
                }}
                className={cn(
                  'min-h-8 rounded-chip px-2.5 font-display text-[11px] font-bold tabular-nums transition-colors',
                  active ? 'bg-gold text-on-gold' : 'text-ink-3 hover:text-ink',
                )}
              >
                {t[option.labelKey]}
              </button>
            )
          })}
        </div>
      </div>

      {loading ? (
        <div
          role="status"
          aria-label={t.probabilityLoading}
          className="skeleton mt-3 h-24 rounded-control bg-card"
        />
      ) : error ? (
        <p role="status" className="mt-3 text-[12px] font-semibold text-ink-2">
          {t.probabilityError}
        </p>
      ) : empty ? (
        <p className="mt-3 rounded-control border border-dashed border-line-strong px-3 py-6 text-center text-[12px] font-semibold text-ink-2">
          {t.probabilityEmpty}
        </p>
      ) : (
        <>
          <div className="mt-3 flex items-center justify-between gap-2">
            <span className="inline-flex min-h-7 items-center gap-1.5 rounded-chip border border-gold/40 bg-gold-soft px-2.5 font-display text-[11px] font-bold text-gold tabular-nums">
              <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-yes" />
              {t.yes} {currentPercent}%
            </span>
          </div>

          <div
            className="relative mt-2 touch-none select-none"
            onPointerMove={handlePointer}
            onPointerDown={handlePointer}
            onPointerLeave={handlePointerLeave}
            onPointerCancel={() => {
              setActiveIndex(null)
            }}
          >
            <svg
              role="img"
              aria-label={`${t.probabilityTitle}: ${t.yes} ${currentPercent}%`}
              viewBox={`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`}
              className="block h-auto w-full"
            >
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--color-gold)" stopOpacity="0.28" />
                  <stop offset="100%" stopColor="var(--color-gold)" stopOpacity="0" />
                </linearGradient>
              </defs>

              {[100, 50, 0].map((value) => {
                const y = yFor(value)
                return (
                  <g key={value}>
                    <line
                      x1={PLOT_LEFT}
                      x2={PLOT_RIGHT}
                      y1={y}
                      y2={y}
                      stroke="var(--color-line)"
                      strokeWidth="1"
                      strokeOpacity="0.7"
                    />
                    <text
                      x={PLOT_LEFT - 5}
                      y={y + 2.5}
                      textAnchor="end"
                      fontSize="8"
                      fill="var(--color-ink-3)"
                    >
                      {value}%
                    </text>
                  </g>
                )
              })}

              <path d={areaPath} fill={`url(#${gradientId})`} />
              <path
                d={linePath}
                fill="none"
                stroke="var(--color-gold)"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />

              <line
                x1={nowX}
                x2={nowX}
                y1={PLOT_TOP}
                y2={PLOT_BOTTOM}
                stroke="var(--color-line-strong)"
                strokeWidth="1"
                strokeDasharray="3 4"
              />
              <text
                x={nowX}
                y={PLOT_TOP - 3}
                textAnchor={nowLabelAnchor}
                fontSize="8"
                fill="var(--color-ink-3)"
              >
                {t.chartNow}
              </text>

              {activePoint && (
                <line
                  x1={activePoint.x}
                  x2={activePoint.x}
                  y1={PLOT_TOP}
                  y2={PLOT_BOTTOM}
                  stroke="var(--color-gold)"
                  strokeWidth="1"
                  strokeOpacity="0.55"
                />
              )}

              {lastCoord && !activePoint && (
                <circle
                  cx={lastCoord.x}
                  cy={lastCoord.y}
                  r="3"
                  fill="var(--color-yes)"
                  stroke="var(--color-night)"
                  strokeWidth="1.5"
                />
              )}
              {activePoint && (
                <circle
                  cx={activePoint.x}
                  cy={activePoint.y}
                  r="3.5"
                  fill="var(--color-gold)"
                  stroke="var(--color-night)"
                  strokeWidth="1.5"
                />
              )}
            </svg>

            {activePoint && (
              <div
                className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-control border border-gold/40 bg-card px-2 py-1 text-[10px] font-semibold text-ink shadow-card"
                style={{
                  left: `${Math.min(86, Math.max(14, (activePoint.x / VIEW_WIDTH) * 100))}%`,
                  top: `${Math.max(18, (activePoint.y / VIEW_HEIGHT) * 100)}%`,
                }}
              >
                {formatPointTime(activePoint.timestamp, lang)} · {t.yes}{' '}
                {activePoint.yes_percent}%
              </div>
            )}
          </div>
        </>
      )}
    </section>
  )
}
