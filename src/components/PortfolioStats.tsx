import { dictionary } from '../locales/dictionary'
import { formatBpsPercent, formatInt } from '../lib/utils'
import type { ApiDashboardStats, Lang } from '../types/market'

interface PortfolioStatsProps {
  stats: ApiDashboardStats | null
  loading: boolean
  error: string | null
  onRetry: () => void
  lang: Lang
}

export function PortfolioStats({ stats, loading, error, onRetry, lang }: PortfolioStatsProps) {
  const t = dictionary[lang]

  if (!stats) {
    if (!error && !loading) return null
    return (
      <section
        aria-label={t.resultsAndStats}
        className="mt-4 rounded-[24px] border border-line bg-surface p-4 shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]"
      >
        {error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-terracotta/40 bg-terracotta/10 px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-notext"
          >
            <span className="min-w-0 flex-1">
              {t.dashboardLoadError}
              {` · ${error}`}
            </span>
            <button
              type="button"
              onClick={onRetry}
              className="min-h-9 rounded-xl border border-terracotta/40 bg-surface px-3 font-display text-[12px] font-bold text-ink transition-colors hover:border-gold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold"
            >
              {t.retry}
            </button>
          </div>
        ) : (
          <p role="status" className="text-[12px] font-semibold text-muted">
            {t.loadingDashboard}
          </p>
        )}
      </section>
    )
  }

  const accuracyBps = stats.accuracy_bps
  const noResults = stats.resolved === 0 || accuracyBps === null

  return (
    <section
      aria-labelledby="portfolio-stats-heading"
      className="mt-4 rounded-[24px] border border-line bg-surface p-4 shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2
          id="portfolio-stats-heading"
          className="font-display text-[14px] font-bold text-ink"
        >
          {t.resultsAndStats}
        </h2>
        <span className="inline-flex min-h-7 items-center gap-1.5 rounded-full bg-gold/20 px-2.5 py-1 font-display text-[11px] font-bold text-ink ring-1 ring-gold/50">
          {t.currentStreak}:{' '}
          <span className="tabular-nums">{formatInt(stats.streak)}</span>
        </span>
      </div>

      <div className="mt-3 rounded-2xl border border-line/70 bg-bg/50 px-3.5 py-3">
        <div className="text-[11px] font-bold uppercase tracking-[0.1em] text-muted">
          {t.accuracy}
        </div>
        <div className="mt-1.5 flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {noResults ? (
            <span className="font-display text-[18px] font-semibold leading-snug text-ink">
              {t.noResultsYet}
            </span>
          ) : (
            <span className="font-display text-[26px] font-bold leading-none tracking-[-0.03em] tabular-nums text-accent">
              {formatBpsPercent(accuracyBps)}
            </span>
          )}
          <span className="text-[12px] font-semibold text-muted">
            {t.resolvedCount}:{' '}
            <strong className="font-display tabular-nums text-ink">
              {formatInt(stats.resolved)}
            </strong>
          </span>
        </div>
      </div>
    </section>
  )
}
