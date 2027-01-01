import { useId } from 'react'
import { Activity, CalendarDays, Sparkles } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { isClosingSoon } from '../lib/closingSoon'
import { formatHorizonLabel } from '../lib/horizon'
import { cn, complementPrice, formatInt, priceToPercent } from '../lib/utils'
import type { HistoryPoint, Lang, Market, Side } from '../types/market'
import { ClosingSoonBadge } from './ClosingSoonBadge'
import { ResolutionTrust } from './ResolutionTrust'
import { Sparkline } from './Sparkline'
import { TibebStrip } from './TibebStrip'

interface MarketCardProps {
  market: Market
  lang: Lang
  onForecast: (market: Market, side: Side) => void
  history?: HistoryPoint[]
  disabled?: boolean
  stale?: boolean
  nowMs: number
}

export function MarketCard({
  market,
  lang,
  onForecast,
  history,
  disabled,
  stale,
  nowMs,
}: MarketCardProps) {
  const t = dictionary[lang]
  const closingSoon = isClosingSoon(market, nowMs)
  const rawId = useId()
  const headingId = `market-title-${rawId.replace(/:/g, '')}`
  const live = market.live
  const yesPrice = market.yes_price_mu
  const yesPercent = yesPrice === null ? null : priceToPercent(yesPrice)
  const noPercent = yesPercent === null ? null : 100 - yesPercent
  const tradeYesPrice = live ? live.buy_yes_price_mu : yesPrice
  const tradeNoPrice = live
    ? live.buy_no_price_mu
    : yesPrice !== null
      ? complementPrice(yesPrice)
      : null
  const marketOpen = !live || live.status === 'OPEN'
  const yesDisabled = Boolean(disabled) || !marketOpen || tradeYesPrice === null
  const noDisabled = Boolean(disabled) || !marketOpen || tradeNoPrice === null
  const horizonLabel = market.resolve_at
    ? formatHorizonLabel(market.resolve_at, lang, t)
    : null

  return (
    <article
      aria-labelledby={headingId}
      className={cn(
        'relative overflow-hidden rounded-card border border-line bg-card shadow-card active:border-line-strong active:bg-inset',
        market.featured && 'border-gold/60',
        closingSoon && 'border-warning',
        !marketOpen && 'text-ink-2',
      )}
    >
      {market.featured && <TibebStrip />}

      <div className={cn('relative', market.featured ? 'p-5' : 'p-4')}>
        {market.featured && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -right-12 -top-12 h-36 w-36 rounded-full bg-gold/10"
          />
        )}

        <div className="relative flex flex-wrap items-center gap-1.5">
          <ClosingSoonBadge market={market} lang={lang} nowMs={nowMs} />

          {market.category && (
            <span className="inline-flex min-h-7 items-center gap-1.5 rounded-chip border border-gold/40 bg-gold-soft px-2.5 py-1 text-[11px] font-bold text-gold">
              <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-gold" />
              {t[market.category]}
            </span>
          )}

          {market.featured && (
            <span className="inline-flex min-h-7 items-center gap-1 rounded-chip border border-gold bg-gold-soft px-2.5 py-1 text-[11px] font-bold text-gold">
              <Sparkles aria-hidden="true" className="h-3 w-3" strokeWidth={2.2} />
              {t.featured}
            </span>
          )}

          {live && live.status !== 'OPEN' && (
            <span className="inline-flex min-h-7 items-center rounded-chip border border-line bg-inset px-2.5 py-1 text-[11px] font-bold text-ink-2">
              {live.status}
            </span>
          )}

          {stale && (
            <span className="inline-flex min-h-7 items-center rounded-chip border border-warning bg-warning-soft px-2.5 py-1 text-[11px] font-bold text-warning">
              {t.stale}
            </span>
          )}

          <span className="inline-flex min-h-7 max-w-full items-center gap-1.5 rounded-chip border border-line bg-inset px-2.5 py-1 text-[11px] leading-none text-ink-2">
            <span className="shrink-0 font-semibold">{t.source}</span>
            <span className="truncate font-bold text-ink">{market.source}</span>
          </span>
        </div>

        <h3
          id={headingId}
          className={cn(
            'relative mt-3.5 font-display font-semibold',
            marketOpen ? 'text-ink' : 'text-ink-2',
            market.featured
              ? 'text-[22px] leading-[1.3]'
              : 'text-[18px] leading-[1.38]',
          )}
        >
          {market.question[lang]}
        </h3>

        <div className="relative mt-4">
          {yesPercent === null ? (
            <div className="flex items-center gap-2">
              <span className="font-display text-[27px] font-bold leading-none text-ink-2">
                —
              </span>
              <span className="text-[12px] font-semibold text-ink-2">{t.noTrades}</span>
            </div>
          ) : (
            <>
              <div className="flex items-end justify-between gap-3">
                <div className="flex items-baseline gap-1.5">
                  <span className="font-display text-[27px] font-bold leading-none text-yes tabular-nums">
                    {yesPercent}%
                  </span>
                  <span className="text-[12px] font-semibold text-ink-2">{t.chance}</span>
                </div>
                <Sparkline points={history} label={t.sparklineLabel} />
              </div>

              <div
                role="meter"
                aria-label={`${yesPercent}% ${t.chance}`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={yesPercent}
                className="mt-2.5 h-2.5 w-full overflow-hidden rounded-full bg-well ring-1 ring-line"
              >
                <div
                  className="meter-fill h-full rounded-full bg-yes"
                  style={{ width: `${yesPercent}%` }}
                />
              </div>

              <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] font-semibold">
                <span className="inline-flex items-center gap-1.5 text-yes">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-yes" />
                  {t.yes} {yesPercent}%
                </span>
                <span className="inline-flex items-center gap-1.5 text-no">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-no" />
                  {t.no} {noPercent}%
                </span>
              </div>
            </>
          )}
        </div>

        <div className="relative mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line pt-3 text-[11px] font-medium text-ink-2">
          {horizonLabel && (
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <CalendarDays aria-hidden="true" className="h-3.5 w-3.5 text-gold" strokeWidth={2.2} />
              <span className="font-bold text-ink">{horizonLabel}</span>
            </span>
          )}

          {market.resolves_on && (
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <CalendarDays aria-hidden="true" className="h-3.5 w-3.5 text-gold" strokeWidth={2.2} />
              <span>{t.resolves}</span>
              <span className="font-bold text-ink tabular-nums">{market.resolves_on}</span>
            </span>
          )}

          {typeof market.volume_points === 'number' && (
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <Activity aria-hidden="true" className="h-3.5 w-3.5 stroke-violet" strokeWidth={2.2} />
              <span>{t.volume}</span>
              <span className="font-bold text-ink tabular-nums">{formatInt(market.volume_points)}</span>
              <span>{t.points}</span>
            </span>
          )}

          {market.mm_quoting && (
            <span className="inline-flex min-h-6 items-center gap-1.5 rounded-chip border border-yes/40 bg-yes-soft px-2 py-0.5 font-bold text-yes">
              <span aria-hidden="true" className="relative inline-flex h-2 w-2 rounded-full bg-yes" />
              {t.quoting}
            </span>
          )}
        </div>

        <div className="relative mt-4 grid grid-cols-2 gap-2.5">
          <button
            type="button"
            disabled={yesDisabled}
            onClick={() => onForecast(market, 'yes')}
            aria-label={`${t.forecast}: ${t.yes} ${tradeYesPrice !== null ? `${formatInt(tradeYesPrice)} mu` : t.noTrades}`}
            title={!marketOpen && live ? live.status : disabled ? t.liveReadOnly : undefined}
            className="flex min-h-[52px] items-center justify-between gap-2 rounded-control border border-yes bg-yes-soft px-3 py-2.5 text-yes transition duration-150 active:border-yes-press active:bg-yes-press active:text-on-yes disabled:cursor-not-allowed disabled:border-line disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
          >
            <span className="font-display text-[15px] font-bold">{t.yes}</span>
            <span className="whitespace-nowrap rounded-chip border border-current/40 px-2.5 py-1 font-display text-[13px] font-bold tabular-nums">
              {tradeYesPrice !== null ? `${formatInt(tradeYesPrice)} mu` : '—'}
            </span>
          </button>

          <button
            type="button"
            disabled={noDisabled}
            onClick={() => onForecast(market, 'no')}
            aria-label={`${t.forecast}: ${t.no} ${tradeNoPrice !== null ? `${formatInt(tradeNoPrice)} mu` : t.noTrades}`}
            title={!marketOpen && live ? live.status : disabled ? t.liveReadOnly : undefined}
            className="flex min-h-[52px] items-center justify-between gap-2 rounded-control border border-no bg-no-soft px-3 py-2.5 text-no transition duration-150 active:border-no-press active:bg-no-press active:text-on-no disabled:cursor-not-allowed disabled:border-line disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
          >
            <span className="font-display text-[15px] font-bold">{t.no}</span>
            <span className="whitespace-nowrap rounded-chip border border-current/40 px-2.5 py-1 font-display text-[13px] font-bold tabular-nums">
              {tradeNoPrice !== null ? `${formatInt(tradeNoPrice)} mu` : '—'}
            </span>
          </button>
        </div>

        <div className="relative mt-3.5">
          <ResolutionTrust market={market} lang={lang} />
        </div>
      </div>
    </article>
  )
}
