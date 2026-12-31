import { RotateCcw, X } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import type { ApiForecastResult, ApiSuggestedMarket, Lang } from '../types/market'
import { TibebStrip } from './TibebStrip'

interface ReentryCardProps {
  result: ApiForecastResult
  suggestedMarket: ApiSuggestedMarket | null
  lang: Lang
  onForecastAgain: (market: ApiSuggestedMarket) => void
  onDismiss: () => void
}

export function ReentryCard({
  result,
  suggestedMarket,
  lang,
  onForecastAgain,
  onDismiss,
}: ReentryCardProps) {
  const t = dictionary[lang]
  const isVoid = result.result === 'void' || result.correct === null
  const resultText = isVoid
    ? t.resultVoid
    : `${result.result === 'yes' ? t.yes : t.no} · ${
        result.correct ? t.resultCorrect : t.resultNotCorrect
      }`

  return (
    <section
      aria-labelledby="reentry-card-heading"
      className="overflow-hidden rounded-card border border-gold bg-gold-soft shadow-card"
    >
      <TibebStrip />
      <div className="relative p-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="text-[11px] font-bold leading-none text-ink-2">
              {t.latestResultTitle}
            </div>
            <h2
              id="reentry-card-heading"
              className="mt-2 font-display text-[17px] font-semibold leading-[1.38] text-ink"
            >
              {result.question}
            </h2>
          </div>
          <button
            type="button"
            onClick={onDismiss}
            aria-label={t.dismiss}
            className="-mr-2 -mt-2 grid h-11 w-11 shrink-0 place-items-center rounded-full text-ink-2 transition-colors hover:bg-inset hover:text-ink"
          >
            <X aria-hidden="true" className="h-4 w-4" strokeWidth={2.2} />
          </button>
        </div>

        <dl className="mt-3 grid grid-cols-2 gap-2.5">
          <div className="min-w-0 rounded-control border border-line bg-inset px-3 py-2.5">
            <dt className="text-[11px] font-semibold leading-snug text-ink-2">{t.yourForecast}</dt>
            <dd className="mt-1 font-display text-[15px] font-bold leading-tight text-ink">
              {t[result.side]}
            </dd>
          </div>
          <div className="min-w-0 rounded-control border border-line bg-inset px-3 py-2.5">
            <dt className="text-[11px] font-semibold leading-snug text-ink-2">{t.resultLabel}</dt>
            <dd className="mt-1 break-words font-display text-[15px] font-bold leading-tight text-ink">
              {resultText}
            </dd>
          </div>
        </dl>

        {suggestedMarket && (
          <button
            type="button"
            onClick={() => onForecastAgain(suggestedMarket)}
            className="mt-3.5 inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-control bg-gold px-4 font-display text-[13px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press active:scale-[0.98]"
          >
            <RotateCcw aria-hidden="true" className="h-4 w-4" strokeWidth={2.4} />
            {t.forecastAgain}
          </button>
        )}
      </div>
    </section>
  )
}
