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
    <div className="mt-4 overflow-hidden rounded-[26px] border border-line bg-surface shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]">
      <TibebStrip />
      <div className="px-5 py-8 text-center">
        {isError ? (
          <div
            aria-hidden="true"
            className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-terracotta/10 text-notext ring-1 ring-terracotta/25"
          >
            <Info className="h-6 w-6" strokeWidth={2.2} />
          </div>
        ) : (
          <div
            role="status"
            aria-label={loadingLabel ?? t.loading}
            className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-green/10 ring-1 ring-gold/40"
          >
            <span className="relative grid h-7 w-7 place-items-center">
              <span className="absolute inset-0 animate-spin rounded-full border-2 border-gold/35 border-t-green" />
              <span className="h-2.5 w-2.5 rotate-45 bg-terracotta" />
            </span>
          </div>
        )}

        <p className="mt-4 font-display text-[17px] font-semibold leading-snug text-ink">
          {isError ? (errorLabel ?? t.loadError) : (loadingLabel ?? t.loading)}
        </p>
        {isError && detail && (
          <p className="mt-1.5 break-words text-[12px] font-medium text-muted">{detail}</p>
        )}

        {isError && onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="mt-5 inline-flex min-h-11 items-center justify-center rounded-2xl bg-green px-5 font-display text-[13px] font-bold text-[#fffaf0] shadow-[0_10px_20px_-12px_rgba(8,77,41,0.85)] ring-1 ring-gold/40 transition duration-150 hover:brightness-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold focus-visible:ring-offset-2 focus-visible:ring-offset-surface active:scale-[0.98]"
          >
            {t.retry}
          </button>
        )}
      </div>
    </div>
  )
}
