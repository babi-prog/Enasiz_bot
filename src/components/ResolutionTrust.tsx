import { useId, useState } from 'react'
import { ChevronDown, Info } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { marketHorizon, parseResolveAt } from '../lib/horizon'
import { cn } from '../lib/utils'
import type { Lang, Market } from '../types/market'
import { TibebStrip } from './TibebStrip'

interface ResolutionTrustProps {
  market: Market
  lang: Lang
  defaultOpen?: boolean
}

function formatResolveDate(resolveRaw: string | null | undefined, lang: Lang): string | null {
  if (!resolveRaw) return null
  const date = parseResolveAt(resolveRaw)
  if (!date) return null
  return new Intl.DateTimeFormat(lang === 'am' ? 'am-ET' : 'en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(date)
}

export function ResolutionTrust({ market, lang, defaultOpen = false }: ResolutionTrustProps) {
  const t = dictionary[lang]
  const rawId = useId().replace(/:/g, '')
  const toggleId = `trust-toggle-${rawId}`
  const regionId = `trust-region-${rawId}`
  const [open, setOpen] = useState(defaultOpen)

  const resolutionSource = market.source.trim() || t.trustNotSpecified
  const fallbackSource = market.live?.fallback_source?.trim() || t.trustNotSpecified
  const resolveDate =
    formatResolveDate(market.resolve_at ?? market.resolves_on, lang) ?? t.trustNoDate
  const timeframe = marketHorizon(market) === 'short' ? t.shortTerm : t.longTerm

  return (
    <div className="overflow-hidden rounded-control border border-line bg-inset">
      <button
        id={toggleId}
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => {
          setOpen((value) => !value)
        }}
        className="flex min-h-11 w-full items-center justify-between gap-3 rounded-control px-3.5 py-2.5 text-left transition-colors hover:bg-pressed active:bg-pressed"
      >
        <span className="inline-flex min-w-0 items-center gap-2">
          <Info aria-hidden="true" className="h-4 w-4 shrink-0 text-gold" strokeWidth={2.2} />
          <span className="font-display text-[12px] font-bold text-ink">{t.howThisResolves}</span>
        </span>
        <ChevronDown
          aria-hidden="true"
          strokeWidth={2.4}
          className={cn(
            'h-4 w-4 shrink-0 text-gold transition-transform duration-150',
            open && 'rotate-180',
          )}
        />
      </button>

      {open && (
        <div
          id={regionId}
          role="region"
          aria-labelledby={toggleId}
          className="border-t border-line px-3.5 pb-3.5 pt-2.5"
        >
          <TibebStrip className="mb-3 h-1.5 rounded-full opacity-80" />

          <dl className="space-y-2 text-[12px] leading-relaxed">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
              <dt className="shrink-0 font-semibold text-ink-2">{t.trustResolutionSource}</dt>
              <dd className="ml-auto min-w-0 break-words text-right font-bold text-ink">
                {resolutionSource}
              </dd>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
              <dt className="shrink-0 font-semibold text-ink-2">{t.trustFallbackSource}</dt>
              <dd className="ml-auto min-w-0 break-words text-right font-bold text-ink">
                {fallbackSource}
              </dd>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
              <dt className="shrink-0 font-semibold text-ink-2">{t.trustResolveDate}</dt>
              <dd className="ml-auto min-w-0 text-right font-bold text-ink tabular-nums">
                {resolveDate}
              </dd>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
              <dt className="shrink-0 font-semibold text-ink-2">{t.trustTimeframe}</dt>
              <dd className="ml-auto text-right font-bold text-ink">{timeframe}</dd>
            </div>
          </dl>

          <p className="mt-3 flex items-start gap-2 rounded-control border border-gold/40 bg-gold-soft px-2.5 py-2.5 text-[12px] leading-relaxed text-ink-2">
            <Info
              aria-hidden="true"
              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold"
              strokeWidth={2.2}
            />
            <span className="min-w-0 flex-1">{t.trustRule}</span>
          </p>
        </div>
      )}
    </div>
  )
}
