import { useId } from 'react'
import { Activity, CalendarDays, Sparkles } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { cn, complementPrice, formatInt, priceToPercent } from '../lib/utils'
import type { Lang, Market, Side } from '../types/market'
import { TibebStrip } from './TibebStrip'

interface MarketCardProps {
  market: Market
  lang: Lang
  onForecast: (market: Market, side: Side) => void
  disabled?: boolean
  stale?: boolean
}

export function MarketCard({ market, lang, onForecast, disabled, stale }: MarketCardProps) {
  const t = dictionary[lang]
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

  return (
    <article
      aria-labelledby={headingId}
      className={cn(
        'relative overflow-hidden rounded-[26px] border border-line bg-surface shadow-[0_14px_32px_-24px_rgba(36,26,16,0.5)]',
        market.featured && 'border-gold/60 shadow-[0_22px_46px_-26px_rgba(8,77,41,0.6)] ring-1 ring-gold/30',
      )}
    >
      {market.featured && <TibebStrip />}

      <div className={cn('relative', market.featured ? 'p-5' : 'p-4')}>
        {market.featured && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -right-12 -top-12 h-36 w-36 rounded-full bg-gold/10 blur-2xl"
          />
        )}

        <div className="relative flex flex-wrap items-center gap-1.5">
          {market.category && (
            <span className="inline-flex min-h-7 items-center gap-1.5 rounded-full bg-green/10 px-2.5 py-1 text-[11px] font-bold uppercase tracking-[0.06em] text-accent ring-1 ring-green/20">
              <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-gold" />
              {t[market.category]}
            </span>
          )}

          {market.featured && (
            <span className="inline-flex min-h-7 items-center gap-1 rounded-full bg-gold/20 px-2.5 py-1 text-[11px] font-bold uppercase tracking-[0.06em] text-ink ring-1 ring-gold/50">
              <Sparkles aria-hidden="true" className="h-3 w-3" strokeWidth={2.2} />
              {t.featured}
            </span>
          )}

          {live && live.status !== 'OPEN' && (
            <span className="inline-flex min-h-7 items-center rounded-full bg-bg px-2.5 py-1 text-[11px] font-bold uppercase tracking-[0.06em] text-muted ring-1 ring-line">
              {live.status}
            </span>
          )}

          {stale && (
            <span className="inline-flex min-h-7 items-center rounded-full bg-terracotta/10 px-2.5 py-1 text-[11px] font-bold uppercase tracking-[0.06em] text-notext ring-1 ring-terracotta/25">
              {t.stale}
            </span>
          )}

          <span className="inline-flex min-h-7 max-w-full items-center gap-1.5 rounded-full border border-line bg-bg/70 px-2.5 py-1 text-[11px] leading-none text-muted">
            <span className="shrink-0 font-semibold">{t.source}</span>
            <span className="truncate font-bold text-ink">{market.source}</span>
          </span>
        </div>

        <h3
          id={headingId}
          className={cn(
            'relative mt-3.5 font-display font-semibold text-ink',
            market.featured
              ? 'text-[22px] leading-[1.3] tracking-[-0.025em]'
              : 'text-[18px] leading-[1.38] tracking-[-0.015em]',
          )}
        >
          {market.question[lang]}
        </h3>

        <div className="relative mt-4">
          {yesPercent === null ? (
            <div className="flex items-center gap-2">
              <span className="font-display text-[27px] font-bold leading-none tracking-[-0.03em] text-muted">
                —
              </span>
              <span className="text-[12px] font-semibold text-muted">{t.noTrades}</span>
            </div>
          ) : (
            <>
              <div className="flex items-baseline gap-1.5">
                <span className="font-display text-[27px] font-bold leading-none tracking-[-0.03em] text-accent tabular-nums">
                  {yesPercent}%
                </span>
                <span className="text-[12px] font-semibold text-muted">{t.chance}</span>
              </div>

              <div
                role="meter"
                aria-label={`${yesPercent}% ${t.chance}`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={yesPercent}
                className="mt-2.5 h-2.5 w-full overflow-hidden rounded-full bg-terracotta shadow-[inset_0_1px_2px_rgba(0,0,0,0.12)] ring-1 ring-black/5"
              >
                <div
                  className="h-full rounded-full bg-green shadow-[inset_0_1px_0_rgba(255,255,255,0.18)]"
                  style={{ width: `${yesPercent}%` }}
                />
              </div>

              <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] font-semibold">
                <span className="inline-flex items-center gap-1.5 text-accent">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-green ring-2 ring-gold/40" />
                  {t.yes} {yesPercent}%
                </span>
                <span className="inline-flex items-center gap-1.5 text-notext">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-terracotta" />
                  {t.no} {noPercent}%
                </span>
              </div>
            </>
          )}
        </div>

        <div className="relative mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line/70 pt-3 text-[11px] font-medium text-muted">
          {market.resolves_on && (
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <CalendarDays aria-hidden="true" className="h-3.5 w-3.5 text-gold" strokeWidth={2.2} />
              <span>{t.resolves}</span>
              <span className="font-bold text-ink tabular-nums">{market.resolves_on}</span>
            </span>
          )}

          {typeof market.volume_points === 'number' && (
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <Activity aria-hidden="true" className="h-3.5 w-3.5 text-terracotta" strokeWidth={2.2} />
              <span>{t.volume}</span>
              <span className="font-bold text-ink tabular-nums">{formatInt(market.volume_points)}</span>
              <span>{t.points}</span>
            </span>
          )}

          {market.mm_quoting && (
            <span className="inline-flex min-h-6 items-center gap-1.5 rounded-full bg-accent/10 px-2 py-0.5 font-bold text-accent ring-1 ring-accent/20">
              <span aria-hidden="true" className="relative flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-gold opacity-60" />
                <span className="relative inline-flex h-2 w-2 rounded-full bg-accent ring-1 ring-gold/40" />
              </span>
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
            className="flex min-h-[52px] items-center justify-between gap-2 rounded-2xl bg-green px-3 py-2.5 text-[#fffaf0] shadow-[0_10px_20px_-12px_rgba(8,77,41,0.85)] ring-1 ring-gold/40 transition duration-150 hover:brightness-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold focus-visible:ring-offset-2 focus-visible:ring-offset-surface active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:brightness-100 disabled:active:scale-100"
          >
            <span className="font-display text-[15px] font-bold">{t.yes}</span>
            <span className="whitespace-nowrap rounded-full bg-[#fffaf0]/10 px-2.5 py-1 font-display text-[13px] font-bold text-gold tabular-nums ring-1 ring-gold/30">
              {tradeYesPrice !== null ? `${formatInt(tradeYesPrice)} mu` : '—'}
            </span>
          </button>

          <button
            type="button"
            disabled={noDisabled}
            onClick={() => onForecast(market, 'no')}
            aria-label={`${t.forecast}: ${t.no} ${tradeNoPrice !== null ? `${formatInt(tradeNoPrice)} mu` : t.noTrades}`}
            title={!marketOpen && live ? live.status : disabled ? t.liveReadOnly : undefined}
            className="flex min-h-[52px] items-center justify-between gap-2 rounded-2xl bg-terracotta px-3 py-2.5 text-[#fffaf0] shadow-[0_10px_20px_-12px_rgba(179,64,42,0.8)] ring-1 ring-[#fffaf0]/15 transition duration-150 hover:brightness-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold focus-visible:ring-offset-2 focus-visible:ring-offset-surface active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:brightness-100 disabled:active:scale-100"
          >
            <span className="font-display text-[15px] font-bold">{t.no}</span>
            <span className="whitespace-nowrap rounded-full bg-[#3a1008]/25 px-2.5 py-1 font-display text-[13px] font-bold text-[#fffaf0] tabular-nums ring-1 ring-[#fffaf0]/20">
              {tradeNoPrice !== null ? `${formatInt(tradeNoPrice)} mu` : '—'}
            </span>
          </button>
        </div>
      </div>
    </article>
  )
}
