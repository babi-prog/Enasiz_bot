import { Check, Wallet, X } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { cn, formatInt, formatPoints } from '../lib/utils'
import type { Lang, Market, Position } from '../types/market'

interface PortfolioProps {
  positions: Position[]
  markets: Market[]
  lang: Lang
}

export function Portfolio({ positions, markets, lang }: PortfolioProps) {
  const t = dictionary[lang]
  const newestFirst = [...positions].sort((a, b) => b.created_at - a.created_at)

  if (newestFirst.length === 0) {
    return (
      <div className="mt-4 rounded-[26px] border border-dashed border-line bg-surface/70 px-6 py-10 text-center">
        <div
          aria-hidden="true"
          className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-green/10 text-accent ring-1 ring-green/20"
        >
          <Wallet className="h-6 w-6" strokeWidth={2} />
        </div>
        <p className="mt-4 font-display text-[17px] font-semibold text-ink">{t.empty}</p>
      </div>
    )
  }

  return (
    <div className="mt-4 space-y-3">
      {newestFirst.map((position) => {
        const market = markets.find((item) => item.id === position.market_id)
        if (!market) return null

        const isYes = position.side === 'yes'
        const fields = [
          { label: t.used, value: `${formatPoints(position.budget_mu)} ${t.points}` },
          { label: t.price, value: `${formatInt(position.price_mu)} mu` },
          { label: t.shares, value: formatInt(position.shares) },
          { label: t.remainder, value: `${formatInt(position.remainder_mu)} mu` },
        ]

        return (
          <article
            key={position.id}
            className="relative overflow-hidden rounded-[24px] border border-line bg-surface p-4 shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]"
          >
            <div className="flex items-start justify-between gap-3">
              <span
                className={cn(
                  'inline-flex min-h-7 items-center gap-1.5 rounded-full px-2.5 py-1 font-display text-[12px] font-bold text-[#fffaf0]',
                  isYes
                    ? 'bg-green ring-1 ring-gold/40'
                    : 'bg-terracotta ring-1 ring-[#fffaf0]/20',
                )}
              >
                {isYes ? (
                  <Check aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.6} />
                ) : (
                  <X aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.6} />
                )}
                {isYes ? t.yes : t.no}
              </span>
              {market.category && (
                <span className="mt-1 text-[11px] font-bold uppercase tracking-[0.06em] text-muted">
                  {t[market.category]}
                </span>
              )}
            </div>

            <h3 className="mt-2.5 font-display text-[17px] font-semibold leading-[1.38] tracking-[-0.015em] text-ink">
              {market.question[lang]}
            </h3>

            <dl className="mt-4 grid grid-cols-2 gap-2.5">
              {fields.map((field) => (
                <div
                  key={field.label}
                  className="min-w-0 rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5"
                >
                  <dt className="text-[11px] font-semibold leading-snug text-muted">{field.label}</dt>
                  <dd className="mt-1 break-words font-display text-[15px] font-bold leading-tight text-ink tabular-nums">
                    {field.value}
                  </dd>
                </div>
              ))}
            </dl>

            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-2xl bg-green px-3.5 py-3 text-[#fffaf0] ring-1 ring-gold/40">
              <span className="text-[12px] font-semibold leading-snug text-[#f6f0e2]/85">
                {t.returnedIfCorrect}
              </span>
              <span className="ml-auto whitespace-nowrap font-display text-[16px] font-bold text-gold tabular-nums">
                {formatInt(position.return_mu)} mu
              </span>
            </div>
          </article>
        )
      })}
    </div>
  )
}
