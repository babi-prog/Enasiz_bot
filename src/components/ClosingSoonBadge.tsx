import { dictionary } from '../locales/dictionary'
import { formatClosingSoonCountdown, isClosingSoon } from '../lib/closingSoon'
import type { Lang, Market } from '../types/market'

interface ClosingSoonBadgeProps {
  market: Market
  lang: Lang
  nowMs: number
}

export function ClosingSoonBadge({ market, lang, nowMs }: ClosingSoonBadgeProps) {
  const t = dictionary[lang]
  if (!isClosingSoon(market, nowMs)) return null
  const countdown = formatClosingSoonCountdown(market, nowMs, t)

  return (
    <span className="inline-flex min-h-7 items-center gap-1.5 rounded-chip border border-warning bg-warning-soft px-2.5 py-1 text-[11px] font-bold text-warning">
      <span aria-hidden="true" className="relative inline-flex h-2 w-2 shrink-0">
        <span className="absolute inline-flex h-full w-full rounded-full bg-warning opacity-70 motion-reduce:hidden animate-ping" />
        <span className="relative inline-flex h-2 w-2 rounded-full bg-warning" />
      </span>
      <span>{t.closingSoon}</span>
      {countdown && <span className="font-semibold tabular-nums">· {countdown}</span>}
    </span>
  )
}
