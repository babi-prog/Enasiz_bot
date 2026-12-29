import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Info } from 'lucide-react'
import { Dashboard } from './components/Dashboard'
import { Header } from './components/Header'
import { LivePortfolio } from './components/LivePortfolio'
import { LiveStatus } from './components/LiveStatus'
import { MarketCard } from './components/MarketCard'
import { OrderSheet } from './components/OrderSheet'
import { Portfolio } from './components/Portfolio'
import { PortfolioStats } from './components/PortfolioStats'
import { ReentryCard } from './components/ReentryCard'
import { TibebStrip } from './components/TibebStrip'
import { dictionary, type DictKey } from './locales/dictionary'
import {
  cancelOrder,
  createClientOrderId,
  describeApiError,
  placeOrderWithRetry,
  selectDataMode,
} from './lib/api'
import { WebApp } from './lib/telegram'
import { useDashboardData, type DashboardMode } from './lib/useDashboard'
import { useLiveSession } from './lib/useLiveSession'
import { cn, formatInt, haptic, isValidPriceMu, WELCOME_GRANT_MU } from './lib/utils'
import type {
  ApiOrder,
  ApiPlaceOrderRequest,
  ApiSuggestedMarket,
  Category,
  Lang,
  Market,
  Position,
  Quote,
  Side,
} from './types/market'

type CategoryFilter = 'all' | Category
type View = 'markets' | 'portfolio' | 'dashboard'
type Toast = { id: number; key: DictKey }
interface PendingLiveOrder {
  key: string
  market_id: number
  payload: ApiPlaceOrderRequest
}

const CATEGORY_FILTERS: CategoryFilter[] = ['all', 'tech', 'sports', 'weather', 'culture', 'exams']

let positionSequence = 0

function createPositionId(): string {
  positionSequence += 1
  return `position-${Date.now()}-${positionSequence}`
}

function detectInitialLang(): Lang {
  let code: string | undefined
  // initDataUnsafe is unverified client data. Use it for language only, never for identity, balance or authorization. A backend must validate initData.
  try {
    code = WebApp.initDataUnsafe?.user?.language_code
  } catch {
    // Telegram APIs are unavailable in a normal browser.
  }
  if (!code) {
    try {
      code = window.navigator.language
    } catch {
      // Fall through to the default language.
    }
  }
  return code?.toLowerCase().startsWith('am') ? 'am' : 'en'
}

function App() {
  const modeSelection = useMemo(() => selectDataMode(), [])
  const isLive = modeSelection.mode === 'live'
  const isMock = modeSelection.mode === 'mock'
  const outsideTelegram = modeSelection.mode === 'outside-telegram'
  const live = useLiveSession(isLive, modeSelection.initData)

  const [lang, setLang] = useState<Lang>(detectInitialLang)
  const [category, setCategory] = useState<CategoryFilter>('all')
  const [view, setView] = useState<View>('markets')
  const [mockBalanceMu, setMockBalanceMu] = useState(WELCOME_GRANT_MU)
  const [mockPositions, setMockPositions] = useState<Position[]>([])
  const [mockMarkets, setMockMarkets] = useState<Market[] | null>(null)
  const [mockMarketsError, setMockMarketsError] = useState<string | null>(null)
  const [mockMarketsAttempt, setMockMarketsAttempt] = useState(0)
  const [reentryDismissed, setReentryDismissed] = useState(false)
  const [sheet, setSheet] = useState<{
    market: Market
    side: Side | null
    initialPoints?: string
  } | null>(null)
  const [toast, setToast] = useState<Toast | null>(null)
  const [orderSubmitting, setOrderSubmitting] = useState(false)
  const [orderError, setOrderError] = useState<string | null>(null)
  const [cancellingOrderId, setCancellingOrderId] = useState<number | null>(null)
  const [orderActionError, setOrderActionError] = useState<string | null>(null)
  // Keyed by user intent so retrying the same intent (including after a dialog reopen)
  // reuses the exact same client_order_id; successful submits clear only that intent.
  const pendingLiveOrdersRef = useRef<Map<string, PendingLiveOrder>>(new Map())
  const toastIdRef = useRef(0)

  const dashboardMode: DashboardMode = isMock ? 'mock' : 'live'
  const dashboardEnabled = isMock || (isLive && live.data !== null)
  const dashboard = useDashboardData(dashboardMode, dashboardEnabled)

  const t = dictionary[lang]
  const balanceMu = isLive
    ? (live.data?.balance_mu ?? null)
    : isMock
      ? mockBalanceMu
      : null
  const livePositionCount =
    live.data?.positions.filter(
      (position) =>
        position.yes_qty > 0 ||
        position.no_qty > 0 ||
        position.reserved_yes > 0 ||
        position.reserved_no > 0,
    ).length ?? 0
  const portfolioCount = isLive ? livePositionCount : isMock ? mockPositions.length : 0
  const modeBadge = isLive ? t.liveMode : isMock ? t.mockMode : undefined

  useEffect(() => {
    try {
      WebApp.ready()
      WebApp.expand()
    } catch {
      // Telegram APIs are unavailable in a normal browser.
    }
  }, [])

  useEffect(() => {
    document.documentElement.lang = lang
  }, [lang])

  useEffect(() => {
    if (!isMock) return
    let cancelled = false
    void (async () => {
      if (import.meta.env.VITE_MOCK_MODE === 'true') {
        try {
          const module = await import('./data/markets')
          if (cancelled) return
          setMockMarkets(module.MARKETS)
          setMockMarketsError(null)
        } catch (error) {
          if (cancelled) return
          setMockMarketsError(describeApiError(error))
        }
      } else {
        if (cancelled) return
        setMockMarketsError('mock mode is disabled')
      }
    })()
    return () => {
      cancelled = true
    }
  }, [isMock, mockMarketsAttempt])

  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => {
      setToast(null)
    }, 2500)
    return () => {
      window.clearTimeout(timer)
    }
  }, [toast])

  const handleToggleLang = useCallback(() => {
    haptic('select')
    setLang((previous) => (previous === 'en' ? 'am' : 'en'))
  }, [])

  const handleCloseSheet = useCallback(() => {
    if (orderSubmitting) return
    setOrderError(null)
    setSheet(null)
  }, [orderSubmitting])

  function handleViewChange(next: View) {
    if (next === view) return
    haptic('select')
    setView(next)
  }

  function handleCategoryChange(next: CategoryFilter) {
    if (next === category) return
    haptic('select')
    setCategory(next)
  }

  function handleForecast(market: Market, side: Side) {
    if (isLive && (!market.live || market.live.status !== 'OPEN')) return
    haptic('select')
    setOrderError(null)
    setSheet({ market, side })
  }

  function handleForecastAgain(suggested: ApiSuggestedMarket) {
    haptic('select')
    setOrderError(null)
    setCategory('all')
    setView('markets')
    const markets = isLive ? (live.data?.markets ?? []) : isMock ? (mockMarkets ?? []) : []
    const match = markets.find(
      (market) => market.live?.numeric_id === suggested.id || market.question.en === suggested.question,
    )
    if (match) {
      // Open the suggested market without choosing a side, amount, or submitting anything.
      setSheet({ market: match, side: null, initialPoints: '' })
    } else if (isLive) {
      void live.refresh()
    }
  }

  async function handleConfirm(side: Side, quote: Quote) {
    if (!sheet) return
    if (isMock) {
      if (
        !Number.isSafeInteger(quote.cost_mu) ||
        quote.cost_mu <= 0 ||
        quote.cost_mu > mockBalanceMu
      ) {
        return
      }

      const position: Position = {
        id: createPositionId(),
        market_id: sheet.market.id,
        side,
        created_at: Date.now(),
        ...quote,
      }

      setMockBalanceMu((previous) => previous - quote.cost_mu)
      setMockPositions((previous) => [position, ...previous])
      setSheet(null)
      haptic('success')
      toastIdRef.current += 1
      setToast({ id: toastIdRef.current, key: 'success' })
      return
    }

    if (!isLive || !live.data) return
    const liveMarket = sheet.market.live
    if (!liveMarket || liveMarket.status !== 'OPEN') return
    if (
      !isValidPriceMu(quote.price_mu) ||
      !Number.isSafeInteger(quote.shares) ||
      quote.shares < 1 ||
      quote.shares > 10_000 ||
      !Number.isSafeInteger(quote.cost_mu) ||
      quote.cost_mu > live.data.balance_mu
    ) {
      return
    }

    const accountId = live.data.account_id
    const intentKey = `${liveMarket.numeric_id}:${side}:${quote.price_mu}:${quote.shares}:${accountId}`
    let pending = pendingLiveOrdersRef.current.get(intentKey)
    if (!pending) {
      pending = {
        key: intentKey,
        market_id: liveMarket.numeric_id,
        payload: {
          account_id: accountId,
          client_order_id: createClientOrderId(accountId),
          outcome: side === 'yes' ? 'YES' : 'NO',
          action: 'BUY',
          price_mu: quote.price_mu,
          qty: quote.shares,
        },
      }
      pendingLiveOrdersRef.current.set(intentKey, pending)
    }

    setOrderSubmitting(true)
    setOrderError(null)
    try {
      const result = await placeOrderWithRetry(pending.market_id, pending.payload)
      pendingLiveOrdersRef.current.delete(intentKey)
      setOrderError(null)
      setSheet(null)
      haptic('success')
      toastIdRef.current += 1
      setToast({
        id: toastIdRef.current,
        key:
          result.order.status === 'FILLED'
            ? 'orderFilled'
            : result.order.status === 'CANCELLED'
              ? 'cancelled'
              : result.fills.length > 0
                ? 'orderPartial'
                : 'orderResting',
      })
      await live.refresh()
      void dashboard.refresh()
    } catch (error) {
      setOrderError(describeApiError(error))
      haptic('error')
    } finally {
      setOrderSubmitting(false)
    }
  }

  async function handleCancelOrder(order: ApiOrder) {
    if (!isLive || !live.data || cancellingOrderId !== null) return
    setCancellingOrderId(order.id)
    setOrderActionError(null)
    try {
      const result = await cancelOrder(order.market_id, order.id, live.data.account_id)
      haptic('success')
      toastIdRef.current += 1
      setToast({
        id: toastIdRef.current,
        key: result.cancelled
          ? 'cancelled'
          : result.order.status === 'FILLED'
            ? 'orderFilled'
            : 'cancelled',
      })
      await live.refresh()
      void dashboard.refresh()
    } catch (error) {
      setOrderActionError(describeApiError(error))
      haptic('error')
    } finally {
      setCancellingOrderId(null)
    }
  }

  const frameMarkets = isLive ? (live.data?.markets ?? []) : isMock ? (mockMarkets ?? []) : []
  const filteredMarkets = isMock
    ? frameMarkets.filter((market) => category === 'all' || market.category === category)
    : frameMarkets
  const orderedMarkets = isMock
    ? [...filteredMarkets].sort((first, second) => Number(second.featured) - Number(first.featured))
    : filteredMarkets

  const marketsContent = isLive ? (
    live.loading && !live.data ? (
      <LiveStatus lang={lang} kind="loading" />
    ) : live.error && !live.data ? (
      <LiveStatus
        lang={lang}
        kind="error"
        detail={live.error}
        onRetry={() => {
          void live.refresh()
        }}
      />
    ) : live.data ? (
      orderedMarkets.length === 0 ? (
        <div className="mt-4 rounded-[26px] border border-dashed border-line bg-surface/70 px-6 py-10 text-center">
          <p className="font-display text-[17px] font-semibold text-ink">{t.noMarkets}</p>
        </div>
      ) : (
        <div className="mt-4 space-y-4">
          {orderedMarkets.map((market) => (
            <MarketCard
              key={market.id}
              market={market}
              lang={lang}
              onForecast={handleForecast}
              stale={live.stale}
            />
          ))}
        </div>
      )
    ) : null
  ) : isMock ? (
    mockMarkets === null && !mockMarketsError ? (
      <LiveStatus lang={lang} kind="loading" />
    ) : mockMarketsError && mockMarkets === null ? (
      <LiveStatus
        lang={lang}
        kind="error"
        detail={mockMarketsError}
        onRetry={() => {
          setMockMarketsAttempt((attempt) => attempt + 1)
        }}
      />
    ) : orderedMarkets.length === 0 ? (
      <div className="mt-4 rounded-[26px] border border-dashed border-line bg-surface/70 px-6 py-10 text-center">
        <p className="font-display text-[17px] font-semibold text-ink">{t.noMarkets}</p>
      </div>
    ) : (
      <div className="mt-4 space-y-4">
        {orderedMarkets.map((market) => (
          <MarketCard
            key={market.id}
            market={market}
            lang={lang}
            onForecast={handleForecast}
          />
        ))}
      </div>
    )
  ) : null

  const dashboardData = dashboard.data?.dashboard ?? null
  const reentryCard =
    dashboardData?.latest_result && !reentryDismissed ? (
      <ReentryCard
        result={dashboardData.latest_result}
        suggestedMarket={dashboardData.suggested_market}
        lang={lang}
        onForecastAgain={handleForecastAgain}
        onDismiss={() => {
          setReentryDismissed(true)
        }}
      />
    ) : null
  const portfolioStats = (
    <PortfolioStats
      stats={dashboardData?.stats ?? null}
      loading={dashboard.loading}
      error={dashboard.error}
      onRetry={() => {
        void dashboard.refresh()
      }}
      lang={lang}
    />
  )

  const portfolioContent = isLive ? (
    live.loading && !live.data ? (
      <LiveStatus lang={lang} kind="loading" />
    ) : live.error && !live.data ? (
      <LiveStatus
        lang={lang}
        kind="error"
        detail={live.error}
        onRetry={() => {
          void live.refresh()
        }}
      />
    ) : live.data ? (
      <>
        {orderActionError && (
          <div
            role="alert"
            className="mt-4 rounded-2xl border border-terracotta/40 bg-terracotta/10 px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-notext"
          >
            {t.orderError}: {orderActionError}
          </div>
        )}
        {reentryCard && <div className="mt-4">{reentryCard}</div>}
        {portfolioStats}
        <LivePortfolio
          portfolio={live.data.portfolio}
          positions={live.data.positions}
          markets={live.data.markets}
          lang={lang}
          stale={live.stale}
          onCancelOrder={(order) => {
            void handleCancelOrder(order)
          }}
          cancellingOrderId={cancellingOrderId}
        />
      </>
    ) : null
  ) : isMock ? (
    <>
      {reentryCard && <div className="mt-4">{reentryCard}</div>}
      {portfolioStats}
      <Portfolio positions={mockPositions} markets={mockMarkets ?? []} lang={lang} />
    </>
  ) : null

  const dashboardContent = isLive ? (
    live.loading && !live.data ? (
      <LiveStatus lang={lang} kind="loading" />
    ) : live.error && !live.data ? (
      <LiveStatus
        lang={lang}
        kind="error"
        detail={live.error}
        onRetry={() => {
          void live.refresh()
        }}
      />
    ) : live.data ? (
      <Dashboard
        lang={lang}
        state={dashboard}
        reentryDismissed={reentryDismissed}
        onDismissReentry={() => {
          setReentryDismissed(true)
        }}
        onForecastAgain={handleForecastAgain}
      />
    ) : null
  ) : isMock ? (
    <Dashboard
      lang={lang}
      state={dashboard}
      reentryDismissed={reentryDismissed}
      onDismissReentry={() => {
        setReentryDismissed(true)
      }}
      onForecastAgain={handleForecastAgain}
    />
  ) : null

  return (
    <div className="min-h-screen overflow-x-hidden bg-bg font-sans text-ink antialiased selection:bg-gold/30 selection:text-ink">
      <div className="mx-auto flex min-h-screen w-full max-w-[480px] flex-col bg-bg shadow-[0_0_80px_rgba(36,26,16,0.10)]">
        <Header
          lang={lang}
          onToggleLang={handleToggleLang}
          balanceMu={balanceMu}
          modeBadge={modeBadge}
        />

        <main className="flex-1 px-4 pb-[max(2rem,env(safe-area-inset-bottom))] pt-4">
          {outsideTelegram ? (
            <section
              role="status"
              className="mt-4 overflow-hidden rounded-[26px] border border-line bg-surface shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]"
            >
              <TibebStrip />
              <div className="px-5 py-8 text-center">
                <div
                  aria-hidden="true"
                  className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-gold/15 text-ink ring-1 ring-gold/40"
                >
                  <Info className="h-6 w-6" strokeWidth={2.2} />
                </div>
                <h2 className="mt-4 font-display text-[19px] font-semibold leading-snug text-ink">
                  {t.openInTelegramTitle}
                </h2>
                <p className="mt-2 text-[13px] font-medium leading-relaxed text-muted">
                  {t.openInTelegramBody}
                </p>
              </div>
            </section>
          ) : (
            <>
              {isLive && live.data && (live.stale || live.error) && (
                <div
                  role="alert"
                  className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-terracotta/40 bg-terracotta/10 px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-notext"
                >
                  <span className="min-w-0 flex-1">
                    {t.stale}
                    {live.error ? ` · ${live.error}` : ''}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      void live.refresh()
                    }}
                    className="min-h-9 rounded-xl border border-terracotta/40 bg-surface px-3 font-display text-[12px] font-bold text-ink transition-colors hover:border-gold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold"
                  >
                    {t.retry}
                  </button>
                </div>
              )}

              <div
                role="group"
                className="grid grid-cols-3 gap-1 rounded-2xl border border-line bg-surface p-1 shadow-[0_10px_24px_-20px_rgba(36,26,16,0.45)]"
              >
            <button
              type="button"
              aria-pressed={view === 'markets'}
              onClick={() => handleViewChange('markets')}
              className={cn(
                'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-2 font-display text-[12px] font-bold leading-tight transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold',
                view === 'markets'
                  ? 'bg-green text-[#fffaf0] shadow-[0_8px_16px_-10px_rgba(8,77,41,0.85)] ring-1 ring-gold/40'
                  : 'text-muted hover:bg-bg/70 hover:text-ink',
              )}
            >
              {t.markets}
            </button>

            <button
              type="button"
              aria-pressed={view === 'portfolio'}
              onClick={() => handleViewChange('portfolio')}
              className={cn(
                'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-2 font-display text-[12px] font-bold leading-tight transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold',
                view === 'portfolio'
                  ? 'bg-green text-[#fffaf0] shadow-[0_8px_16px_-10px_rgba(8,77,41,0.85)] ring-1 ring-gold/40'
                  : 'text-muted hover:bg-bg/70 hover:text-ink',
              )}
            >
              {t.portfolio}
              {portfolioCount > 0 && (
                <span
                  className={cn(
                    'inline-flex min-h-5 min-w-5 items-center justify-center rounded-full px-1.5 font-display text-[11px] font-bold tabular-nums',
                    view === 'portfolio'
                      ? 'bg-[#fffaf0]/15 text-gold ring-1 ring-gold/30'
                      : 'bg-gold/20 text-ink ring-1 ring-gold/40',
                  )}
                >
                  {formatInt(portfolioCount)}
                </span>
              )}
            </button>

            <button
              type="button"
              aria-pressed={view === 'dashboard'}
              onClick={() => handleViewChange('dashboard')}
              className={cn(
                'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-2 font-display text-[12px] font-bold leading-tight transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold',
                view === 'dashboard'
                  ? 'bg-green text-[#fffaf0] shadow-[0_8px_16px_-10px_rgba(8,77,41,0.85)] ring-1 ring-gold/40'
                  : 'text-muted hover:bg-bg/70 hover:text-ink',
              )}
            >
              {t.dashboard}
            </button>
          </div>

          {view === 'markets' ? (
            <>
              {isMock && (
                <div
                  role="group"
                  aria-label={t.markets}
                  className="-mx-4 mt-4 flex gap-2 overflow-x-auto px-4 pb-1 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
                >
                  {CATEGORY_FILTERS.map((filter) => {
                    const label = filter === 'all' ? t.all : t[filter]
                    const active = category === filter
                    return (
                      <button
                        key={filter}
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleCategoryChange(filter)}
                        className={cn(
                          'inline-flex min-h-11 shrink-0 items-center justify-center whitespace-nowrap rounded-full border px-4 font-display text-[13px] font-bold transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold focus-visible:ring-offset-2 focus-visible:ring-offset-bg active:scale-[0.98]',
                          active
                            ? 'border-green bg-green text-[#fffaf0] shadow-[0_8px_16px_-10px_rgba(8,77,41,0.8)] ring-1 ring-gold/40'
                            : 'border-line bg-surface text-muted hover:border-gold hover:text-ink',
                        )}
                      >
                        {label}
                      </button>
                    )
                  })}
                </div>
              )}

              {marketsContent}
            </>
          ) : view === 'portfolio' ? (
            portfolioContent
          ) : (
            dashboardContent
          )}
            </>
          )}

          <footer className="mt-6 flex items-start gap-2 rounded-2xl border border-line/70 bg-surface/60 px-3.5 py-3 text-[11px] leading-relaxed text-muted">
            <Info aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" strokeWidth={2.2} />
            <p>{t.disclaimer}</p>
          </footer>
        </main>
      </div>

      <OrderSheet
        key={
          sheet
            ? `${sheet.market.id}:${sheet.side ?? 'none'}:${sheet.initialPoints ?? 'default'}`
            : 'closed'
        }
        market={sheet?.market ?? null}
        initialSide={sheet?.side ?? null}
        initialPoints={sheet?.initialPoints}
        lang={lang}
        balanceMu={balanceMu}
        onClose={handleCloseSheet}
        onConfirm={(side, quote) => {
          void handleConfirm(side, quote)
        }}
        submitting={orderSubmitting}
        submitError={orderError}
        stale={isLive && live.stale}
      />

      <div
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className="pointer-events-none fixed inset-x-0 bottom-[max(1.25rem,env(safe-area-inset-bottom))] z-40 flex justify-center px-4"
      >
        {toast && (
          <div className="flex min-h-12 items-center gap-2.5 rounded-full border border-gold/50 bg-green px-4 py-2.5 text-[#fffaf0] shadow-[0_18px_36px_-14px_rgba(8,77,41,0.85)]">
            <span
              aria-hidden="true"
              className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-gold text-green"
            >
              <Check className="h-3.5 w-3.5" strokeWidth={3} />
            </span>
            <span className="font-display text-[13px] font-bold">{t[toast.key]}</span>
          </div>
        )}
      </div>
    </div>
  )
}

export default App
