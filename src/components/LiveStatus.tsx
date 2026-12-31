import { Info } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import type { Lang } from '../types/market'
import { TibebStrip } from './TibebStrip'

interface LiveStatusProps {
  lang: Lang
  kind: 'loading' | 'error'
  detail?: string | null
  onRetry?: () => void
  loadingLabel?: string
  errorLabel?: string
}

export function LiveStatus({
  lang,
  kind,
  detail,
  onRetry,
  loadingLabel,
  errorLabel,
}: LiveStatusProps) {
  const t = dictionary[lang]
  const isError = kind === 'error'

  return (
    <div className="mt-4 overflow-hidden rounded-card border border-line bg-card shadow-card">
      <TibebStrip />
      <div className="px-5 py-8 text-center">
        {isError ? (
          <div
            aria-hidden="true"
            className="mx-auto grid h-14 w-14 place-items-center rounded-control border border-error bg-error-soft text-error"
          >
            <Info className="h-6 w-6" strokeWidth={2.2} />
          </div>
        ) : (
          <div
            role="status"
            aria-label={loadingLabel ?? t.loading}
            className="mx-auto grid h-14 w-14 place-items-center rounded-control bg-gold-soft ring-1 ring-gold/40"
          >
            <span className="relative grid h-7 w-7 place-items-center">
              <span className="absolute inset-0 animate-spin rounded-full border-2 border-gold/35 border-t-gold" />
              <span className="h-2.5 w-2.5 rotate-45 bg-violet" />
            </span>
          </div>
        )}

        <p className="mt-4 font-display text-[17px] font-semibold leading-snug text-ink">
          {isError ? (errorLabel ?? t.loadError) : (loadingLabel ?? t.loading)}
        </p>
        {isError && detail && (
          <p className="mt-1.5 break-words text-[12px] font-medium text-ink-2">{detail}</p>
        )}

        {isError && onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="mt-5 inline-flex min-h-11 items-center justify-center rounded-control bg-gold px-5 font-display text-[13px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press active:scale-[0.98]"
          >
            {t.retry}
          </button>
        )}
      </div>
    </div>
  )
}
