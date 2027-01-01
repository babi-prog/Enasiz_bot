import { dictionary } from '../locales/dictionary'
import { formatInt, splitMu } from '../lib/utils'
import type { Lang } from '../types/market'
import { TibebStrip } from './TibebStrip'

interface HeaderProps {
  lang: Lang
  onToggleLang: () => void
  balanceMu: number | null
  modeBadge?: string
  openForecasts: number | null
  pointsInPlayMu: number | null
}

export function Header({
  lang,
  onToggleLang,
  balanceMu,
  modeBadge,
  openForecasts,
  pointsInPlayMu,
}: HeaderProps) {
  const t = dictionary[lang]
  const balance = balanceMu === null ? null : splitMu(balanceMu)
  const pointsInPlay = pointsInPlayMu === null ? null : splitMu(pointsInPlayMu).points
  const showStats = openForecasts !== null || pointsInPlay !== null

  return (
    <header className="relative overflow-hidden border-b border-line bg-gradient-to-b from-raised via-raised to-night">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-20 -top-24 h-64 w-64 rounded-full border-[22px] border-gold/20"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-4 -top-8 h-36 w-36 rounded-full border border-violet/20"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -bottom-20 -left-16 h-48 w-48 rotate-45 rounded-[36px] border-[18px] border-violet/10"
      />

      <div className="relative mx-auto w-full max-w-[480px] px-4 pb-5 pt-[max(1rem,env(safe-area-inset-top))]">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="relative grid h-12 w-12 shrink-0 place-items-center overflow-hidden rounded-control border border-gold bg-gold-soft shadow-card">
              <img
                src="/enasiz-mark.png"
                alt=""
                width={48}
                height={48}
                className="h-12 w-12 object-cover"
              />
            </span>
            <div className="min-w-0">
              <h1 className="font-display text-[32px] font-bold leading-none tracking-tight text-ink">
                enasiz
              </h1>
              {modeBadge && (
                <span className="mt-1.5 inline-flex min-h-6 items-center gap-1.5 rounded-chip border border-gold bg-gold-soft px-2.5 py-0.5 font-display text-[11px] font-bold text-gold">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-success" />
                  {modeBadge}
                </span>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={onToggleLang}
            lang={lang === 'en' ? 'am' : 'en'}
            className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full border border-line-strong bg-card px-4 font-display text-sm font-bold text-gold transition-colors duration-150 hover:border-gold active:bg-pressed"
          >
            {lang === 'en' ? 'አማ' : 'EN'}
          </button>
        </div>

        <p className="relative mt-3 max-w-[22rem] text-[14px] font-semibold leading-snug text-ink-2">
          {t.heroValue}
        </p>

        {showStats && (
          <div className="relative mt-4 flex flex-wrap gap-2">
            {openForecasts !== null && (
              <div className="min-w-0 flex-1 rounded-control border border-line bg-card px-3 py-2.5 shadow-card">
                <div className="text-[10px] font-bold leading-none text-ink-3">
                  {t.heroOpenForecasts}
                </div>
                <div className="mt-1.5 font-display text-[22px] font-bold leading-none text-ink tabular-nums">
                  {formatInt(openForecasts)}
                </div>
              </div>
            )}
            {pointsInPlay !== null && (
              <div className="min-w-0 flex-1 rounded-control border border-line bg-card px-3 py-2.5 shadow-card">
                <div className="text-[10px] font-bold leading-none text-ink-3">
                  {t.heroPointsInPlay}
                </div>
                <div className="mt-1.5 font-display text-[22px] font-bold leading-none text-ink tabular-nums">
                  {formatInt(pointsInPlay)}
                  <span className="ml-1 text-[11px] font-semibold text-ink-2">{t.points}</span>
                </div>
              </div>
            )}
          </div>
        )}

        <div className="relative mt-4 overflow-hidden rounded-card border border-gold bg-gold-soft px-4 py-4 text-ink shadow-card">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -right-6 -top-10 h-32 w-32 rotate-45 rounded-[28px] border-[12px] border-gold/20"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-10 right-12 h-24 w-24 rotate-45 rounded-card border border-gold/20"
          />

          <div className="relative flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="text-[11px] font-bold leading-none text-gold">{t.balance}</div>
              <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="font-display text-[36px] font-bold leading-none text-gold tabular-nums">
                  {balance === null ? '—' : formatInt(balance.points)}
                </span>
                <span className="text-[13px] font-semibold text-ink-2">{t.points}</span>
              </div>
              {balance !== null && (
                <div className="mt-1.5 text-[12px] font-semibold text-ink-2">
                  {t.remainderLabel}:{' '}
                  <span className="font-display font-bold tabular-nums text-gold">
                    {formatInt(balance.remainder_mu)} mu
                  </span>
                </div>
              )}
            </div>

            <div
              aria-hidden="true"
              className="relative grid h-14 w-14 shrink-0 place-items-center rounded-full border border-gold bg-inset"
            >
              <span className="absolute h-7 w-7 rotate-45 rounded-[6px] border-2 border-gold/80" />
              <span className="absolute h-3 w-3 rotate-45 bg-violet" />
              <span className="absolute h-1.5 w-1.5 rounded-full bg-gold" />
            </div>
          </div>
        </div>
      </div>

      <TibebStrip />
    </header>
  )
}
