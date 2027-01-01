import { useId } from 'react'
import { Flame, Search, X } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { marketYesPercent } from '../lib/hot'
import type { Lang, Market } from '../types/market'

interface MarketSearchProps {
  lang: Lang
  query: string
  onQueryChange: (value: string) => void
  trending: Market[]
  onOpen: (market: Market) => void
}

export function MarketSearch({
  lang,
  query,
  onQueryChange,
  trending,
  onOpen,
}: MarketSearchProps) {
  const t = dictionary[lang]
  const rawId = useId().replace(/:/g, '')
  const inputId = `market-search-${rawId}`
  const trendingId = `trending-forecasts-${rawId}`
  const showTrending = query.trim().length === 0 && trending.length > 0

  return (
    <div role="search" className="mt-5">
      <label htmlFor={inputId} className="sr-only">
        {t.searchLabel}
      </label>
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3"
          strokeWidth={2.2}
        />
        <input
          id={inputId}
          type="search"
          value={query}
          onChange={(event) => {
            onQueryChange(event.target.value)
          }}
          autoComplete="off"
          placeholder={t.searchPlaceholder}
          className="min-h-12 w-full rounded-control border border-line-strong bg-well px-10 text-[14px] font-semibold text-ink outline-none transition-colors placeholder:text-ink-3 focus:border-gold focus:ring-2 focus:ring-gold [&::-webkit-search-cancel-button]:hidden"
        />
        {query.length > 0 && (
          <button
            type="button"
            aria-label={t.searchClear}
            onClick={() => {
              onQueryChange('')
            }}
            className="absolute right-2 top-1/2 grid h-9 w-9 -translate-y-1/2 place-items-center rounded-full text-ink-3 transition-colors hover:bg-inset hover:text-ink"
          >
            <X aria-hidden="true" className="h-4 w-4" strokeWidth={2.2} />
          </button>
        )}
      </div>

      {showTrending && (
        <div className="mt-3" aria-labelledby={trendingId}>
          <div className="flex items-center gap-1.5 px-1">
            <Flame aria-hidden="true" className="h-3.5 w-3.5 text-gold" strokeWidth={2.2} />
            <h3 id={trendingId} className="font-display text-[12px] font-bold text-ink-2">
              {t.searchTrendingLabel}
            </h3>
          </div>
          <ul className="mt-2 divide-y divide-line overflow-hidden rounded-control border border-line bg-inset">
            {trending.map((market) => {
              const percent = marketYesPercent(market)
              return (
                <li key={market.id}>
                  <button
                    type="button"
                    onClick={() => {
                      onOpen(market)
                    }}
                    className="flex min-h-12 w-full items-center gap-2.5 px-3 py-2 text-left transition-colors hover:bg-card active:bg-pressed"
                  >
                    <Flame
                      aria-hidden="true"
                      className="h-4 w-4 shrink-0 text-gold"
                      strokeWidth={2.2}
                    />
                    <span className="min-w-0 flex-1 text-[13px] font-semibold leading-snug text-ink">
                      {market.question[lang]}
                    </span>
                    <span className="inline-flex min-h-7 shrink-0 items-center rounded-chip border border-gold/40 bg-gold-soft px-2 font-display text-[12px] font-bold tabular-nums text-gold">
                      {percent === null ? '—' : `${percent}%`}
                      <span className="sr-only"> {t.chance}</span>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      )}
    </div>
  )
}
