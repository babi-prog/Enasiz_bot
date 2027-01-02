import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react'
import { Check, Info, X } from 'lucide-react'
import { WebApp } from '../lib/telegram'
import { useMinuteNow } from '../lib/closingSoon'
import { useMarketHistory } from '../lib/useMarketHistory'
import { dictionary } from '../locales/dictionary'
import {
  computeOrderImpact,
  formatMuAsPoints,
  marketBestAskQuantity,
} from '../lib/orderImpact'
import {
  cn,
  complementPrice,
  formatExactMu,
  formatInt,
  haptic,
  MU_PER_POINT,
  quoteForecast,
} from '../lib/utils'
import type { HistoryRange, Lang, Market, Quote, Side } from '../types/market'
import { ProbabilityChart } from './ProbabilityChart'
import { ResolutionTrust } from './ResolutionTrust'

interface OrderSheetProps {
  market: Market | null
  initialSide?: Side | null
  initialPoints?: string
  lang: Lang
  balanceMu: number | null
  onClose: () => void
  onConfirm: (side: Side, quote: Quote) => void
  submitting?: boolean
  submitError?: string | null
  stale?: boolean
}

interface OrderSheetContentProps extends Omit<OrderSheetProps, 'market'> {
  market: Market
}

const PRESETS = [10, 50, 100, 500] as const
const POINTS_PATTERN = /^[1-9]\d{0,6}$/
const MAX_LIVE_SHARES = 10_000
const FOCUSABLE_SELECTOR = [
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'a[href]',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

function getFocusable(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (element) =>
      element.getAttribute('aria-hidden') !== 'true' &&
      (element.offsetWidth > 0 || element.offsetHeight > 0 || element.getClientRects().length > 0),
  )
}

export function OrderSheet(props: OrderSheetProps) {
  if (!props.market) return null
  return <OrderSheetContent {...props} market={props.market} />
}

function OrderSheetContent({
  market,
  initialSide = null,
  initialPoints = '100',
  lang,
  balanceMu,
  onClose,
  onConfirm,
  submitting = false,
  submitError = null,
  stale = false,
}: OrderSheetContentProps) {
  const t = dictionary[lang]
  const rawId = useId().replace(/:/g, '')
  const titleId = `sheet-title-${rawId}`
  const inputId = `sheet-points-${rawId}`
  const errorId = `sheet-error-${rawId}`

  const [side, setSide] = useState<Side | null>(initialSide)
  const [points, setPoints] = useState(initialPoints)
  const [dragOffset, setDragOffset] = useState(0)
  const [dragging, setDragging] = useState(false)
  const [historyRange, setHistoryRange] = useState<HistoryRange>('1d')
  const nowMs = useMinuteNow()
  const marketHistory = useMarketHistory(market.live?.numeric_id ?? null, historyRange)

  const dialogRef = useRef<HTMLDivElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const dragStartYRef = useRef<number | null>(null)
  const confirmLockedRef = useRef(false)
  const onCloseRef = useRef(onClose)

  const live = market.live
  const marketOpen = !live || live.status === 'OPEN'
  const yesPrice = live ? live.buy_yes_price_mu : market.yes_price_mu
  const noPrice = live
    ? live.buy_no_price_mu
    : market.yes_price_mu !== null
      ? complementPrice(market.yes_price_mu)
      : null
  const priceMu = side === null ? null : side === 'yes' ? yesPrice : noPrice

  const pointsValid = POINTS_PATTERN.test(points)
  const pointsValue = pointsValid ? Number(points) : 0
  const budgetMu = pointsValid ? pointsValue * MU_PER_POINT : 0
  const quote =
    side !== null && pointsValid && priceMu !== null ? quoteForecast(budgetMu, priceMu) : null
  const askQty =
    side !== null && pointsValid && priceMu !== null
      ? marketBestAskQuantity(market, side, priceMu)
      : null
  const impact =
    side !== null && pointsValid && priceMu !== null && budgetMu > 0
      ? computeOrderImpact(budgetMu, priceMu, askQty)
      : null
  const tooSmall = side !== null && pointsValid && priceMu !== null && quote === null
  const tooManyShares =
    live !== undefined && quote !== null && quote.shares > MAX_LIVE_SHARES
  const insufficient = quote !== null && balanceMu !== null && budgetMu > balanceMu
  const errorMessage = !marketOpen
    ? t.marketClosed
    : side === null
      ? null
      : priceMu === null
        ? t.noTrades
        : !pointsValid
          ? t.invalid
          : tooSmall
            ? t.tooSmall
            : tooManyShares
              ? t.tooManyShares
              : insufficient
                ? t.insufficient
                : null
  const canConfirm =
    side !== null && quote !== null && errorMessage === null && balanceMu !== null
  const impactBlocked = errorMessage !== null

  useEffect(() => {
    if (!submitting) confirmLockedRef.current = false
  }, [submitting, submitError])

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  // Move focus into the dialog and return it to the opener on close.
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeButtonRef.current?.focus()
    return () => {
      if (opener && opener !== document.body && document.contains(opener)) {
        opener.focus()
      }
    }
  }, [])

  // Lock background scrolling and restore the previous inline value on close.
  useEffect(() => {
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previousOverflow
    }
  }, [])

  // In Telegram 7.7+, keep vertical swipes from closing the Mini App while the sheet is open.
  useEffect(() => {
    let locked = false
    try {
      if (WebApp.platform !== 'unknown' && WebApp.isVersionAtLeast('7.7')) {
        WebApp.disableVerticalSwipes()
        locked = true
      }
    } catch {
      // Telegram APIs are unavailable in a normal browser.
    }
    return () => {
      if (!locked) return
      try {
        WebApp.enableVerticalSwipes()
      } catch {
        // Telegram APIs are unavailable in a normal browser.
      }
    }
  }, [])

  // In Telegram 6.1+, wire the native BackButton to close the sheet.
  useEffect(() => {
    const handleBack = () => {
      onCloseRef.current()
    }
    let listening = false
    try {
      if (WebApp.platform !== 'unknown' && WebApp.isVersionAtLeast('6.1')) {
        WebApp.BackButton.onClick(handleBack)
        listening = true
        WebApp.BackButton.show()
      }
    } catch {
      // Telegram APIs are unavailable in a normal browser.
    }
    return () => {
      if (!listening) return
      try {
        WebApp.BackButton.hide()
        WebApp.BackButton.offClick(handleBack)
      } catch {
        // Telegram APIs are unavailable in a normal browser.
      }
    }
  }, [])

  function chooseSide(next: Side) {
    if (next === side) return
    setSide(next)
    haptic('select')
  }

  function choosePreset(preset: number) {
    setPoints(String(preset))
    haptic('select')
  }

  function handlePointsChange(raw: string) {
    if (raw === '') {
      setPoints('')
      return
    }
    if (POINTS_PATTERN.test(raw)) {
      setPoints(raw)
    }
  }

  function handleConfirm() {
    if (confirmLockedRef.current || side === null || !quote || !canConfirm || submitting) return
    confirmLockedRef.current = true
    onConfirm(side, quote)
  }

  function handleKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      onClose()
      return
    }
    if (event.key !== 'Tab') return

    const dialog = dialogRef.current
    if (!dialog) return
    const focusable = getFocusable(dialog)
    if (focusable.length === 0) {
      event.preventDefault()
      dialog.focus()
      return
    }

    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    const active = document.activeElement
    const activeInside = active instanceof Node && dialog.contains(active) && active !== dialog

    if (event.shiftKey) {
      if (!activeInside || active === first) {
        event.preventDefault()
        last.focus()
      }
    } else if (!activeInside || active === last) {
      event.preventDefault()
      first.focus()
    }
  }

  function handlePointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType === 'mouse' && event.button !== 0) return
    dragStartYRef.current = event.clientY
    setDragging(true)
    setDragOffset(0)
    try {
      event.currentTarget.setPointerCapture(event.pointerId)
    } catch {
      // Pointer capture is optional.
    }
  }

  function handlePointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    const startY = dragStartYRef.current
    if (startY === null) return
    const delta = event.clientY - startY
    setDragOffset(delta > 0 ? delta : 0)
  }

  function finishDrag(event: ReactPointerEvent<HTMLDivElement>, cancelled: boolean) {
    const startY = dragStartYRef.current
    if (startY === null) return
    dragStartYRef.current = null
    const delta = event.clientY - startY
    setDragging(false)
    setDragOffset(0)
    try {
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId)
      }
    } catch {
      // Pointer capture is optional.
    }
    if (!cancelled && delta > 80) {
      onClose()
    }
  }

  function handleLostPointerCapture() {
    if (dragStartYRef.current === null) return
    dragStartYRef.current = null
    setDragging(false)
    setDragOffset(0)
  }

  const money = (value: number) => `${formatInt(value)} mu`

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center">
      <div
        aria-hidden="true"
        onClick={onClose}
        className="absolute inset-0 bg-scrim"
      />

      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={handleKeyDown}
        style={{
          transform: dragOffset > 0 ? `translate3d(0, ${dragOffset}px, 0)` : undefined,
          transition: dragging ? 'none' : 'transform 160ms ease-out',
        }}
        className="relative z-10 flex max-h-[92dvh] w-full max-w-[480px] flex-col overflow-hidden rounded-t-sheet border-t border-line bg-sheet text-ink shadow-card outline-none"
      >
        <div
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={(event) => finishDrag(event, false)}
          onPointerCancel={(event) => finishDrag(event, true)}
          onLostPointerCapture={handleLostPointerCapture}
          className="flex shrink-0 cursor-grab touch-none select-none justify-center pb-2 pt-3 active:cursor-grabbing"
        >
          <span aria-hidden="true" className="h-1.5 w-12 rounded-full bg-line-strong" />
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pb-5">
          <div className="flex items-center justify-between gap-3">
            {market.category && (
              <span className="inline-flex min-h-7 items-center gap-1.5 rounded-chip border border-gold/40 bg-gold-soft px-2.5 py-1 text-[11px] font-bold text-gold">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-gold" />
                {t[market.category]}
              </span>
            )}
            <button
              ref={closeButtonRef}
              type="button"
              onClick={onClose}
              aria-label={t.close}
              className="-mr-2 grid h-11 w-11 shrink-0 place-items-center rounded-full text-ink-2 transition-colors hover:bg-inset hover:text-ink"
            >
              <X aria-hidden="true" className="h-5 w-5" strokeWidth={2.2} />
            </button>
          </div>

          <h2
            id={titleId}
            className="mt-1.5 font-display text-[21px] font-semibold leading-[1.32] text-ink"
          >
            {market.question[lang]}
          </h2>

          {live && stale && (
            <p
              role="status"
              className="mt-3 rounded-control border border-warning bg-warning-soft px-3 py-2 text-[11px] font-semibold leading-relaxed text-ink"
            >
              {t.stale}
            </p>
          )}

          <div className="mt-4">
            <ProbabilityChart
              points={marketHistory.points}
              loading={marketHistory.loading}
              error={marketHistory.error}
              lang={lang}
              range={historyRange}
              onRangeChange={setHistoryRange}
              nowMs={nowMs}
            />
          </div>

          <div className="mt-5">
            <div className="text-[12px] font-bold text-ink-2">{t.yourForecast}</div>
            <div className="mt-2 grid grid-cols-2 gap-2 rounded-card border border-line bg-inset p-1.5">
              <button
                type="button"
                aria-pressed={side === 'yes'}
                onClick={() => chooseSide('yes')}
                className={cn(
                  'flex min-h-12 items-center justify-between gap-2 rounded-control border px-3 py-2 text-left transition-all duration-150',
                  side === 'yes'
                    ? 'side-yes-selected border-yes bg-yes text-on-yes'
                    : 'border-yes bg-yes-soft text-yes active:border-yes-press active:bg-yes-press active:text-on-yes',
                )}
              >
                <span className="font-display text-sm font-bold">{t.yes}</span>
                <span className="whitespace-nowrap rounded-chip border border-current/40 px-2 py-0.5 font-display text-[12px] font-bold tabular-nums">
                  {yesPrice === null ? '—' : money(yesPrice)}
                </span>
              </button>

              <button
                type="button"
                aria-pressed={side === 'no'}
                onClick={() => chooseSide('no')}
                className={cn(
                  'flex min-h-12 items-center justify-between gap-2 rounded-control border px-3 py-2 text-left transition-all duration-150',
                  side === 'no'
                    ? 'side-no-selected border-no bg-no text-on-no'
                    : 'border-no bg-no-soft text-no active:border-no-press active:bg-no-press active:text-on-no',
                )}
              >
                <span className="font-display text-sm font-bold">{t.no}</span>
                <span className="whitespace-nowrap rounded-chip border border-current/40 px-2 py-0.5 font-display text-[12px] font-bold tabular-nums">
                  {noPrice === null ? '—' : money(noPrice)}
                </span>
              </button>
            </div>
            {side === null && marketOpen && (
              <p className="mt-2 text-[11px] font-semibold text-ink-2">{t.chooseSide}</p>
            )}
          </div>

          <div className="mt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor={inputId} className="text-[13px] font-bold text-ink">
                {t.amount}
              </label>
              <span className="inline-flex flex-wrap items-center gap-1 rounded-chip bg-inset px-2.5 py-1 text-[11px] font-semibold text-ink-2 ring-1 ring-line">
                {`${t.balance}: `}
                <strong className="font-display font-bold text-ink tabular-nums">
                  {balanceMu === null ? '—' : formatExactMu(balanceMu, t.points)}
                </strong>
              </span>
            </div>

            <div className="mt-2.5 grid grid-cols-4 gap-2">
              {PRESETS.map((preset) => {
                const active = points === String(preset)
                return (
                  <button
                    key={preset}
                    type="button"
                    aria-pressed={active}
                    aria-label={`${preset} ${t.points}`}
                    onClick={() => choosePreset(preset)}
                    className={cn(
                      'min-h-11 rounded-control border px-1 font-display text-sm font-bold tabular-nums transition-all duration-150 active:scale-[0.98]',
                      active
                        ? 'border-gold bg-gold-soft text-gold'
                        : 'border-line bg-card text-ink hover:border-line-strong',
                    )}
                  >
                    {preset}
                  </button>
                )
              })}
            </div>

            <div className="relative mt-2.5">
              <input
                id={inputId}
                type="text"
                inputMode="numeric"
                pattern="[1-9][0-9]{0,6}"
                maxLength={7}
                autoComplete="off"
                enterKeyHint="done"
                value={points}
                onChange={(event) => handlePointsChange(event.target.value)}
                aria-invalid={!pointsValid}
                aria-describedby={errorMessage ? errorId : undefined}
                className={cn(
                  'min-h-12 w-full rounded-control border bg-well px-4 pr-20 font-display text-[17px] font-bold tabular-nums text-ink outline-none transition-colors placeholder:text-ink-3 focus:border-gold focus:ring-2 focus:ring-gold disabled:border-line disabled:bg-card disabled:text-ink-3',
                  errorMessage ? 'border-error text-error' : 'border-line-strong',
                )}
              />
              <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-[12px] font-semibold text-ink-2">
                {t.points}
              </span>
            </div>
          </div>

          {marketOpen && impact !== null && (
            <div className="mt-4 rounded-card border border-line bg-inset p-3">
              <div className="text-[12px] font-bold text-ink-2">{t.impactPreview}</div>
              <dl className="mt-2 space-y-2 text-[13px]">
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <dt className="text-ink-2">
                    {t.impactCurrentPrice}
                    <span className="mt-0.5 block text-[10px] font-medium leading-snug text-ink-3">
                      {t.impactCurrentPriceNote}
                    </span>
                  </dt>
                  <dd className="ml-auto whitespace-nowrap font-display font-bold text-ink tabular-nums">
                    {impact.impliedPercent}%
                  </dd>
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <dt className="text-ink-2">{t.impactShares}</dt>
                  <dd className="ml-auto font-semibold text-ink tabular-nums">
                    {impact.belowOneShare ? '0' : formatInt(impact.shares)}
                  </dd>
                </div>
                {!impact.belowOneShare && (
                  <>
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <dt className="text-ink-2">{t.cost}</dt>
                      <dd className="ml-auto whitespace-nowrap font-semibold text-ink tabular-nums">
                        {money(impact.costMu)}
                      </dd>
                    </div>
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <dt className="text-ink-2">{t.remainder}</dt>
                      <dd className="ml-auto whitespace-nowrap font-semibold text-ink tabular-nums">
                        {money(impact.remainderMu)}
                      </dd>
                    </div>
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 border-t border-line pt-2">
                      <dt className="font-semibold text-ink">{t.returnedIfCorrect}</dt>
                      <dd
                        className={cn(
                          'ml-auto whitespace-nowrap font-display text-[15px] font-bold tabular-nums',
                          impactBlocked ? 'text-ink-2' : 'text-success',
                        )}
                      >
                        {`${formatMuAsPoints(impact.payoutMu)} ${t.points}`}
                      </dd>
                    </div>
                    <div
                      className={cn(
                        'flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-control border px-3 py-2',
                        impactBlocked
                          ? 'border-line bg-card'
                          : 'border-success/40 bg-success-soft',
                      )}
                    >
                      <dt className="font-semibold text-ink">{t.net}</dt>
                      <dd
                        className={cn(
                          'ml-auto whitespace-nowrap font-display text-[15px] font-bold tabular-nums',
                          impactBlocked ? 'text-ink-2' : 'text-success',
                        )}
                      >
                        {`+${formatMuAsPoints(impact.profitMu)} ${t.points}`}
                      </dd>
                    </div>
                  </>
                )}
              </dl>
              {impact.belowOneShare && (
                <p className="mt-2.5 rounded-control border border-warning bg-warning-soft px-2.5 py-2 text-[11px] font-semibold leading-snug text-ink">
                  {t.tooSmall}
                </p>
              )}
              {impact.depthShortfall !== null && impact.askQty !== null && (
                <p className="mt-2.5 rounded-control border border-warning bg-warning-soft px-2.5 py-2 text-[11px] font-semibold leading-snug text-ink">
                  {t.impactDepth
                    .replace('{available}', formatInt(impact.askQty))
                    .replace('{remaining}', formatInt(impact.depthShortfall))}
                </p>
              )}
            </div>
          )}

          <div className="mt-4">
            <ResolutionTrust market={market} lang={lang} defaultOpen />
          </div>

          <p className="mt-3.5 flex items-start gap-2 rounded-card border border-dashed border-line-strong px-3 py-3 text-[11px] leading-relaxed text-ink-2">
            <Info aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" strokeWidth={2.2} />
            <span>{t.disclaimer}</span>
          </p>
        </div>

        <div className="shrink-0 border-t border-line bg-sheet px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 shadow-card">
          {errorMessage && (
            <p
              id={errorId}
              role="alert"
              className="mb-2.5 flex items-start gap-1.5 text-[12px] font-semibold text-error"
            >
              <Info aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2.2} />
              {errorMessage}
            </p>
          )}
          {submitError && (
            <p
              role="alert"
              className="mb-2.5 break-words rounded-control border border-error bg-error-soft px-3 py-2 text-[12px] font-semibold text-ink"
            >
              {t.orderError}: {submitError}
            </p>
          )}
          <button
            type="button"
            onClick={handleConfirm}
            disabled={!canConfirm || submitting}
            className="flex min-h-[52px] w-full items-center justify-center gap-2 rounded-control bg-gold px-5 font-display text-[15px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press disabled:cursor-not-allowed disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
          >
            {submitting ? (
              <span
                aria-hidden="true"
                className="h-4 w-4 animate-spin rounded-full border-2 border-on-gold/40 border-t-on-gold"
              />
            ) : (
              <Check aria-hidden="true" className="h-4 w-4" strokeWidth={2.6} />
            )}
            {submitting ? t.submitting : t.confirm}
          </button>
        </div>
      </div>
    </div>
  )
}
