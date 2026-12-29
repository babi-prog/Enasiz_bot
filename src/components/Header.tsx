import { dictionary } from '../locales/dictionary'
import { formatInt, splitMu } from '../lib/utils'
import type { Lang } from '../types/market'
import { TibebStrip } from './TibebStrip'

interface HeaderProps {
  lang: Lang
  onToggleLang: () => void
  balanceMu: number | null
  modeBadge?: string
}

export function Header({ lang, onToggleLang, balanceMu, modeBadge }: HeaderProps) {
  const t = dictionary[lang]
  const balance = balanceMu === null ? null : splitMu(balanceMu)

  return (
    <header className="relative overflow-hidden border-b border-line bg-surface">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-20 -top-24 h-64 w-64 rounded-full border-[22px] border-gold/20"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-4 -top-8 h-36 w-36 rounded-full border border-green/10"
      />

      <div className="relative mx-auto w-full max-w-[480px] px-4 pb-5 pt-[max(1rem,env(safe-area-inset-top))]">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="relative grid h-9 w-9 shrink-0 place-items-center rounded-[12px] bg-green shadow-[0_6px_16px_rgba(8,77,41,0.22)] ring-1 ring-gold/50"
              >
                <span className="h-3.5 w-3.5 rotate-45 rounded-[2px] border-[3px] border-gold" />
                <span className="absolute h-1.5 w-1.5 rotate-45 rounded-[1px] bg-terracotta" />
              </span>
              <h1 className="font-display text-[30px] font-bold leading-none tracking-[-0.045em] text-ink">
                enasiz
              </h1>
            </div>
            <p className="mt-1.5 text-[13px] font-medium leading-snug text-muted">{t.tagline}</p>
            {modeBadge && (
              <span className="mt-1.5 inline-flex min-h-6 items-center gap-1.5 rounded-full bg-gold/20 px-2.5 py-0.5 font-display text-[11px] font-bold uppercase tracking-[0.06em] text-ink ring-1 ring-gold/50">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-green" />
                {modeBadge}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={onToggleLang}
            lang={lang === 'en' ? 'am' : 'en'}
            className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full border border-line bg-bg px-4 font-display text-sm font-bold text-ink shadow-[0_1px_0_rgba(36,26,16,0.04)] transition-colors duration-150 hover:border-gold hover:bg-gold/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold focus-visible:ring-offset-2 focus-visible:ring-offset-surface active:bg-gold/20"
          >
            {lang === 'en' ? 'አማ' : 'EN'}
          </button>
        </div>

        <div className="relative mt-4 overflow-hidden rounded-[24px] bg-green px-4 py-4 text-[#fffaf0] shadow-[0_14px_30px_-16px_rgba(8,77,41,0.65)] ring-1 ring-gold/40">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -right-6 -top-10 h-32 w-32 rotate-45 rounded-[28px] border-[12px] border-gold/20"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-10 right-12 h-24 w-24 rotate-45 rounded-[20px] border border-gold/20"
          />

          <div className="relative flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="text-[11px] font-bold uppercase leading-none tracking-[0.12em] text-gold">
                {t.balance}
              </div>
              <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="font-display text-[36px] font-bold leading-none tracking-[-0.035em] text-[#fffaf0] tabular-nums">
                  {balance === null ? '—' : formatInt(balance.points)}
                </span>
                <span className="text-[13px] font-semibold text-[#f6f0e2]/80">{t.points}</span>
              </div>
              {balance !== null && (
                <div className="mt-1.5 text-[12px] font-semibold text-[#f6f0e2]/85">
                  {t.remainderLabel}:{' '}
                  <span className="font-display font-bold tabular-nums text-gold">
                    {formatInt(balance.remainder_mu)} mu
                  </span>
                </div>
              )}
            </div>

            <div
              aria-hidden="true"
              className="relative grid h-14 w-14 shrink-0 place-items-center rounded-full border border-gold/30 bg-[#063d20]"
            >
              <span className="absolute h-7 w-7 rotate-45 rounded-[6px] border-2 border-gold/80" />
              <span className="absolute h-3 w-3 rotate-45 bg-terracotta" />
              <span className="absolute h-1.5 w-1.5 rounded-full bg-gold" />
            </div>
          </div>
        </div>
      </div>

      <TibebStrip />
    </header>
  )
}
