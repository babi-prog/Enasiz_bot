import { cn } from '../lib/utils'
import type { HistoryPoint } from '../types/market'

interface SparklineProps {
  points?: HistoryPoint[]
  label: string
  className?: string
}

export function Sparkline({ points, label, className }: SparklineProps) {
  if (!points || points.length < 2) return null
  const series = [...points]
    .map((point) => ({ percent: point.yes_percent, ms: Date.parse(point.timestamp) }))
    .filter((point) => Number.isFinite(point.ms))
    .sort((first, second) => first.ms - second.ms)
  if (series.length < 2) return null

  const values = series.map((point) => point.percent)
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min
  const width = 64
  const height = 20
  const pad = 2
  const coords = series.map((point, index) => {
    const x = pad + (index / (series.length - 1)) * (width - pad * 2)
    const normalized = span === 0 ? 0.5 : (point.percent - min) / span
    const y = height - pad - normalized * (height - pad * 2)
    return [x, y] as const
  })
  const linePath = coords
    .map(([x, y], index) => `${index === 0 ? 'M' : 'L'} ${x.toFixed(2)} ${y.toFixed(2)}`)
    .join(' ')
  const first = coords[0]
  const last = coords[coords.length - 1]
  const areaPath = `${linePath} L ${last[0].toFixed(2)} ${height} L ${first[0].toFixed(2)} ${height} Z`

  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className={cn('h-5 w-16 shrink-0 overflow-visible', className)}
    >
      <path d={areaPath} fill="var(--color-gold)" fillOpacity={0.16} />
      <path
        d={linePath}
        fill="none"
        stroke="var(--color-gold)"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  )
}
