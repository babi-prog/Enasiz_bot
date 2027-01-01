import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { CalendarDays } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { isClosingSoon } from '../lib/closingSoon'
import { marketHorizon } from '../lib/horizon'
import {
  formatResolveDate,
  marketSideHasQuote,
  marketSideMultiplier,
  marketYesPercent,
} from '../lib/hot'
import { cn } from '../lib/utils'
import type { HistoryPoint, Lang, Market, Side } from '../types/market'
import { ClosingSoonBadge } from './ClosingSoonBadge'
import { ResolutionTrust } from './ResolutionTrust'
import { Sparkline } from './Sparkline'

const AUTO_ADVANCE_MS = 4_000
const TOUCH_RESUME_MS = 2_500
const TRACK_PADDING_PX = 16

interface HotMarketsCarouselProps {
  markets: Market[]
  histories?: Record<number, HistoryPoint[]>
  lang: Lang
  onOpen: (market: Market) => void
  onForecast: (market: Market, side: Side) => void
  paused?: boolean
  nowMs: number
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  })

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    const handleChange = (event: MediaQueryListEvent) => {
      setReduced(event.matches)
    }
    query.addEventListener('change', handleChange)
    return () => {
      query.removeEventListener('change', handleChange)
    }
  }, [])

  return reduced
}

export function HotMarketsCarousel({
  markets,
  histories,
  lang,
  onOpen,
  onForecast,
  paused: externalPaused = false,
  nowMs,
}: HotMarketsCarouselProps) {
  const t = dictionary[lang]
  const reducedMotion = usePrefersReducedMotion()
  const trackRef = useRef<HTMLDivElement>(null)
  const cardRefs = useRef<Array<HTMLDivElement | null>>([])
  const activeRef = useRef(0)
  const touchTimerRef = useRef<number | null>(null)
  const [active, setActive] = useState(0)
  const [hoverPaused, setHoverPaused] = useState(false)
  const [touchPaused, setTouchPaused] = useState(false)
  const [pressPaused, setPressPaused] = useState(false)
  const paused = hoverPaused || touchPaused || pressPaused || externalPaused

  const scrollToCard = useCallback((index: number, behavior: ScrollBehavior) => {
    const track = trackRef.current
    const card = cardRefs.current[index]
    if (!track || !card) return
    const trackRect = track.getBoundingClientRect()
    const cardRect = card.getBoundingClientRect()
    const target = track.scrollLeft + (cardRect.left - trackRect.left) - TRACK_PADDING_PX
    track.scrollTo({ left: Math.max(0, target), behavior })
  }, [])

  useEffect(() => {
    if (activeRef.current >= markets.length) {
      activeRef.current = 0
      setActive(0)
      scrollToCard(0, 'auto')
    }
  }, [markets.length, scrollToCard])

  useEffect(() => {
    if (reducedMotion || paused || markets.length <= 1) return
    const timer = window.setInterval(() => {
      const next = (activeRef.current + 1) % markets.length
      activeRef.current = next
      setActive(next)
      scrollToCard(next, 'smooth')
    }, AUTO_ADVANCE_MS)
    return () => {
      window.clearInterval(timer)
    }
  }, [markets.length, paused, reducedMotion, scrollToCard])

  useEffect(() => {
    return () => {
      if (touchTimerRef.current !== null) {
        window.clearTimeout(touchTimerRef.current)
      }
    }
  }, [])

  const pauseForTouch = useCallback(() => {
    if (touchTimerRef.current !== null) {
      window.clearTimeout(touchTimerRef.current)
      touchTimerRef.current = null
    }
    setTouchPaused(true)
  }, [])

  const resumeAfterTouch = useCallback(() => {
    if (touchTimerRef.current !== null) {
      window.clearTimeout(touchTimerRef.current)
    }
    touchTimerRef.current = window.setTimeout(() => {
      setTouchPaused(false)
      touchTimerRef.current = null
    }, TOUCH_RESUME_MS)
  }, [])

  function handlePointerEnter(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType === 'mouse') setHoverPaused(true)
  }

  function handlePointerLeave(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType === 'mouse') setHoverPaused(false)
  }

  function handleScroll() {
    const track = trackRef.current
    if (!track) return
    const trackRect = track.getBoundingClientRect()
    const center = trackRect.left + trackRect.width / 2
    let bestIndex = 0
    let bestDistance = Number.POSITIVE_INFINITY
    cardRefs.current.forEach((card, index) => {
      if (!card || index >= markets.length) return
      const cardRect = card.getBoundingClientRect()
      const distance = Math.abs(cardRect.left + cardRect.width / 2 - center)
      if (distance < bestDistance) {
        bestDistance = distance
        bestIndex = index
      }
    })
    if (bestIndex !== activeRef.current) {
      activeRef.current = bestIndex
      setActive(bestIndex)
    }
  }

  function goTo(index: number) {
    activeRef.current = index
    setActive(index)
    scrollToCard(index, reducedMotion ? 'auto' : 'smooth')
  }

  if (markets.length === 0) return null

  return (
    <section aria-label={t.hotCarouselLabel} className="mt-3">
      <div
        ref={trackRef}
        role="group"
        aria-roledescription="carousel"
        aria-label={t.hotCarouselLabel}
        onScroll={handleScroll}
        onPointerEnter={handlePointerEnter}
        onPointerLeave={handlePointerLeave}
        onTouchStart={pauseForTouch}
        onTouchEnd={resumeAfterTouch}
        onTouchCancel={resumeAfterTouch}
        className="-mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-2 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {markets.map((market, index) => (
          <HotMarketCard
            key={market.id}
            market={market}
            history={
              market.live ? histories?.[market.live.numeric_id] : undefined
            }
            lang={lang}
            nowMs={nowMs}
            cardRef={(element) => {
              cardRefs.current[index] = element
            }}
            onOpen={() => onOpen(market)}
            onForecastSide={(side) => onForecast(market, side)}
            onPressStart={() => {
              setPressPaused(true)
            }}
            onPressEnd={() => {
              setPressPaused(false)
            }}
          />
        ))}
      </div>

      {markets.length > 1 && (
        <div className="mt-1 flex items-center justify-center gap-0.5">
          {markets.map((market, index) => (
            <button
              key={market.id}
              type="button"
              aria-label={t.hotSlideLabel.replace('{n}', String(index + 1))}
              aria-current={active === index ? 'true' : undefined}
              onClick={() => goTo(index)}
              className="grid h-8 w-8 place-items-center rounded-full transition-colors hover:bg-inset"
            >
              <span
                aria-hidden="true"
                className={cn(
                  'block h-1.5 rounded-full transition-all duration-200',
                  active === index ? 'w-5 bg-gold' : 'w-1.5 bg-line-strong',
                )}
              />
            </button>
          ))}
        </div>
      )}
    </section>
  )
}

interface HotMarketCardProps {
  market: Market
  history?: HistoryPoint[]
  lang: Lang
  nowMs: number
  cardRef: (element: HTMLDivElement | null) => void
  onOpen: () => void
  onForecastSide: (side: Side) => void
  onPressStart: () => void
  onPressEnd: () => void
}

function HotMarketCard({
  market,
  history,
  lang,
  nowMs,
  cardRef,
  onOpen,
  onForecastSide,
  onPressStart,
  onPressEnd,
}: HotMarketCardProps) {
  const t = dictionary[lang]
  const closingSoon = isClosingSoon(market, nowMs)
  const yesPercent = marketYesPercent(market)
  const noPercent = yesPercent === null ? null : 100 - yesPercent
  const bucketLabel = marketHorizon(market) === 'short' ? t.shortTerm : t.longTerm
  const resolveLabel = formatResolveDate(market, lang, t)
  const yesHasQuote = marketSideHasQuote(market, 'yes')
  const noHasQuote = marketSideHasQuote(market, 'no')
  const yesMultiplier = marketSideMultiplier(market, 'yes')
  const noMultiplier = marketSideMultiplier(market, 'no')
  const yesButtonText = !yesHasQuote
    ? `${t.yes} · ${t.hotNoQuote}`
    : yesMultiplier
      ? `${t.yes} · ${yesMultiplier}`
      : yesPercent !== null
        ? `${t.yes} · ${yesPercent}%`
        : t.yes
  const noButtonText = !noHasQuote
    ? `${t.no} · ${t.hotNoQuote}`
    : noMultiplier
      ? `${t.no} · ${noMultiplier}`
      : noPercent !== null
        ? `${t.no} · ${noPercent}%`
        : t.no
  const yesAria = `${t.forecast}: ${t.yes} — ${market.question[lang]} — ${
    !yesHasQuote ? t.hotNoQuote : (yesMultiplier ?? (yesPercent !== null ? `${yesPercent}%` : t.yes))
  }`
  const noAria = `${t.forecast}: ${t.no} — ${market.question[lang]} — ${
    !noHasQuote ? t.hotNoQuote : (noMultiplier ?? (noPercent !== null ? `${noPercent}%` : t.no))
  }`

  return (
    <div
      ref={cardRef}
      className={cn(
        'flex w-[82%] shrink-0 snap-start flex-col rounded-card border bg-card p-4 text-left shadow-card transition-colors active:border-line-strong active:bg-inset',
        closingSoon ? 'border-warning' : 'border-line',
      )}
    >
      <button
        type="button"
        onClick={onOpen}
        className="flex w-full flex-col text-left"
      >
      <span className="flex flex-wrap items-center gap-1.5">
        <ClosingSoonBadge market={market} lang={lang} nowMs={nowMs} />
        <span className="inline-flex min-h-6 items-center gap-1.5 rounded-chip border border-gold/40 bg-gold-soft px-2.5 py-1 text-[11px] font-bold text-gold">
          <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-gold" />
          {bucketLabel}
        </span>
        {resolveLabel && (
          <span className="inline-flex min-h-6 items-center gap-1.5 rounded-chip border border-line bg-inset px-2.5 py-1 text-[11px] font-semibold text-ink-2">
            <CalendarDays aria-hidden="true" className="h-3 w-3 text-gold" strokeWidth={2.2} />
            {resolveLabel}
          </span>
        )}
      </span>

      <span className="mt-3 line-clamp-3 block min-h-[3.85rem] font-display text-[16px] font-semibold leading-snug text-ink">
        {market.question[lang]}
      </span>

      <span className="mt-3 block">
        {yesPercent === null || noPercent === null ? (
          <span className="flex items-center gap-2 text-[12px] font-semibold text-ink-2">
            <span className="font-display text-[22px] font-bold leading-none text-ink-2">—</span>
            {t.noTrades}
          </span>
        ) : (
          <>
            <span className="flex items-end justify-between gap-3">
              <span className="flex items-baseline gap-1.5">
                <span className="font-display text-[24px] font-bold leading-none text-yes tabular-nums">
                  {yesPercent}%
                </span>
                <span className="text-[12px] font-semibold text-ink-2">{t.chance}</span>
              </span>
              <Sparkline points={history} label={t.sparklineLabel} />
            </span>

            <span className="mt-2.5 flex items-center gap-2.5">
              <span
                role="meter"
                aria-label={`${yesPercent}% ${t.chance}`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={yesPercent}
                className="relative block h-3.5 min-w-0 flex-1 rounded-chip bg-well ring-1 ring-line"
              >
                <span
                  aria-hidden="true"
                  className="absolute inset-0 block overflow-hidden rounded-chip"
                >
                  <span
                    className="absolute inset-y-0 left-0 block bg-yes"
                    style={{ width: `${yesPercent}%` }}
                  />
                  <span
                    className="absolute inset-y-0 right-0 block bg-no/70"
                    style={{ width: `${noPercent}%` }}
                  />
                  <span className="rope-stripe absolute inset-0 block" />
                </span>
                <span
                  aria-hidden="true"
                  style={{ left: `${yesPercent}%` }}
                  className="absolute top-1/2 block h-5 w-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-night bg-gold shadow-glow-gold"
                />
              </span>
              <span className="inline-flex min-h-6 shrink-0 items-center rounded-chip border border-yes/40 bg-yes-soft px-2 py-1 font-display text-[11px] font-bold text-yes tabular-nums">
                {t.yes} {yesPercent}%
              </span>
            </span>

            <span className="mt-1.5 flex items-center justify-between gap-2 text-[11px] font-bold">
              <span className="inline-flex items-center gap-1.5 text-yes">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-yes" />
                {t.yes} {yesPercent}%
              </span>
              <span className="inline-flex items-center gap-1.5 text-no">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-no" />
                {t.no} {noPercent}%
              </span>
            </span>
          </>
        )}
      </span>
      </button>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <button
          type="button"
          disabled={!yesHasQuote}
          onClick={(event) => {
            event.stopPropagation()
            onForecastSide('yes')
          }}
          onPointerDown={(event) => {
            event.stopPropagation()
            onPressStart()
          }}
          onPointerUp={onPressEnd}
          onPointerCancel={onPressEnd}
          onPointerLeave={onPressEnd}
          aria-label={yesAria}
          className={cn(
            'flex min-h-12 touch-none items-center justify-center rounded-control border px-2 py-2 text-center font-display text-[12px] font-bold leading-tight transition duration-150',
            yesHasQuote
              ? 'border-yes bg-yes-soft text-yes active:border-yes-press active:bg-yes-press active:text-on-yes'
              : 'cursor-not-allowed border-line bg-inset text-ink-3',
          )}
        >
          <span className="min-w-0 break-words">{yesButtonText}</span>
        </button>
        <button
          type="button"
          disabled={!noHasQuote}
          onClick={(event) => {
            event.stopPropagation()
            onForecastSide('no')
          }}
          onPointerDown={(event) => {
            event.stopPropagation()
            onPressStart()
          }}
          onPointerUp={onPressEnd}
          onPointerCancel={onPressEnd}
          onPointerLeave={onPressEnd}
          aria-label={noAria}
          className={cn(
            'flex min-h-12 touch-none items-center justify-center rounded-control border px-2 py-2 text-center font-display text-[12px] font-bold leading-tight transition duration-150',
            noHasQuote
              ? 'border-no bg-no-soft text-no active:border-no-press active:bg-no-press active:text-on-no'
              : 'cursor-not-allowed border-line bg-inset text-ink-3',
          )}
        >
          <span className="min-w-0 break-words">{noButtonText}</span>
        </button>
      </div>

      <div className="mt-3">
        <ResolutionTrust market={market} lang={lang} />
      </div>
    </div>
  )
}
