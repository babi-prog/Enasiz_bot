import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Flame, Info, Lightbulb, Sparkles } from 'lucide-react'
import { AdminPanel } from './components/AdminPanel'
import { Dashboard } from './components/Dashboard'
import { Header } from './components/Header'
import { HotMarketsCarousel } from './components/HotMarketsCarousel'
import { LivePortfolio } from './components/LivePortfolio'
import { LiveStatus } from './components/LiveStatus'
import { MarketCard } from './components/MarketCard'
import { MarketSearch } from './components/MarketSearch'
import { OrderSheet } from './components/OrderSheet'
import { Portfolio } from './components/Portfolio'
import { PortfolioStats } from './components/PortfolioStats'
import { ReentryCard } from './components/ReentryCard'
import { SuggestMarketSheet } from './components/SuggestMarketSheet'
import { TibebStrip } from './components/TibebStrip'
import { dictionary, type DictKey } from './locales/dictionary'
import {
  cancelOrder,
  createClientOrderId,
  describeApiError,
  placeOrderWithRetry,
  selectDataMode,
} from './lib/api'
import { CATEGORY_OPTIONS } from './lib/categories'
import { useMinuteNow } from './lib/closingSoon'
import { marketHorizon, type HorizonFilter } from './lib/horizon'
import { isOpenMarket, rankHotMarkets } from './lib/hot'
import { WebApp } from './lib/telegram'
import { useDashboardData, type DashboardMode } from './lib/useDashboard'
import { useLiveSession } from './lib/useLiveSession'
import { useSparkHistories } from './lib/useMarketHistory'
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

type CategoryFilter = 'all' | 'trending' | Category
type View = 'markets' | 'portfolio' | 'dashboard'
type Toast = { id: number; key: DictKey }
interface PendingLiveOrder {
  key: string
  market_id: number
  payload: ApiPlaceOrderRequest
}

const HORIZON_FILTERS: HorizonFilter[] = ['all', 'short', 'long']
const HORIZON_FILTER_KEYS: Record<HorizonFilter, DictKey> = {
  all: 'all',
  short: 'shortTerm',
  long: 'longTerm',
}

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
  const nowMinute = useMinuteNow()
  const [category, setCategory] = useState<CategoryFilter>('all')
  const [horizon, setHorizon] = useState<HorizonFilter>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [view, setView] = useState<View>('markets')
  const [adminOpen, setAdminOpen] = useState(false)
  const [suggestOpen, setSuggestOpen] = useState(false)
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

  function handleHorizonChange(next: HorizonFilter) {
    if (next === horizon) return
    haptic('select')
    setHorizon(next)
  }

  function handleForecast(market: Market, side: Side) {
    if (isLive && (!market.live || market.live.status !== 'OPEN')) return
    haptic('select')
    setOrderError(null)
    setSheet({ market, side })
  }

  function handleOpenMarket(market: Market) {
    if (isLive && (!market.live || market.live.status !== 'OPEN')) return
    haptic('select')
    setOrderError(null)
    setSheet({ market, side: null })
  }

  function handleForecastAgain(suggested: ApiSuggestedMarket) {
    haptic('select')
    setOrderError(null)
    setCategory('all')
    setHorizon('all')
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
  const presentCategories = CATEGORY_OPTIONS.filter((option) =>
    frameMarkets.some((market) => market.category === option),
  )
  const categoryMarkets =
    category === 'trending'
      ? rankHotMarkets(frameMarkets, frameMarkets.length)
      : category === 'all'
        ? frameMarkets
        : frameMarkets.filter((market) => market.category === category)
  const horizonCounts: Record<HorizonFilter, number> = {
    all: categoryMarkets.length,
    short: 0,
    long: 0,
  }
  for (const market of categoryMarkets) {
    horizonCounts[marketHorizon(market)] += 1
  }
  const filteredMarkets =
    horizon === 'all'
      ? categoryMarkets
      : categoryMarkets.filter((market) => marketHorizon(market) === horizon)
  const orderedMarkets =
    isMock && category !== 'trending'
      ? [...filteredMarkets].sort((first, second) => Number(second.featured) - Number(first.featured))
      : filteredMarkets
  const normalizedQuery = searchQuery.trim().toLowerCase()
  const hasSearch = normalizedQuery.length > 0
  const visibleMarkets = hasSearch
    ? orderedMarkets.filter((market) => {
        const en = market.question.en.toLowerCase()
        const am = market.question.am.toLowerCase()
        return en.includes(normalizedQuery) || am.includes(normalizedQuery)
      })
    : orderedMarkets
  const hotMarkets = rankHotMarkets(frameMarkets)
  const sparklineIds = Array.from(
    new Set(
      [...visibleMarkets, ...hotMarkets]
        .map((market) => market.live?.numeric_id)
        .filter((id): id is number => id !== undefined),
    ),
  ).sort((first, second) => first - second)
  const sparklineHistories = useSparkHistories(
    isLive ? sparklineIds.join(',') : '',
  )
  const openMarketCount = frameMarkets.filter(isOpenMarket).length
  const heroOpenForecasts = isLive
    ? live.data
      ? openMarketCount
      : null
    : isMock
      ? mockMarkets
        ? openMarketCount
        : null
      : null
  const heroPointsInPlayMu =
    isLive && live.data
      ? frameMarkets
          .filter(isOpenMarket)
          .reduce((total, market) => total + Math.max(0, market.live?.collateral_mu ?? 0), 0)
      : null

  const emptyMarketsState = hasSearch ? (
    <div className="mt-4 rounded-card border border-dashed border-line-strong bg-card px-6 py-8 text-center">
      <p className="font-display text-[17px] font-semibold text-ink-2">{t.searchNoResultsTitle}</p>
      <p className="mt-2 break-words text-[13px] font-medium leading-relaxed text-ink-3">
        {t.searchNoResultsBody.replace('{query}', searchQuery.trim())}
      </p>
      {isLive && live.data && (
        <button
          type="button"
          onClick={() => {
            haptic('select')
            setSuggestOpen(true)
          }}
          className="mt-4 inline-flex min-h-11 items-center justify-center gap-2 rounded-control bg-gold px-4 font-display text-[13px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press"
        >
          <Lightbulb aria-hidden="true" className="h-4 w-4" strokeWidth={2.2} />
          {t.suggestEntry}
        </button>
      )}
    </div>
  ) : (
    <div className="mt-4 rounded-card border border-dashed border-line-strong bg-card px-6 py-10 text-center">
      <p className="font-display text-[17px] font-semibold text-ink-2">{t.noMarkets}</p>
    </div>
  )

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
      visibleMarkets.length === 0 ? (
        emptyMarketsState
      ) : (
        <div className="mt-4 space-y-4">
          {visibleMarkets.map((market) => (
            <MarketCard
              key={market.id}
              market={market}
              lang={lang}
              onForecast={handleForecast}
              history={
                market.live ? sparklineHistories[market.live.numeric_id] : undefined
              }
              stale={live.stale}
              nowMs={nowMinute}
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
    ) : visibleMarkets.length === 0 ? (
      emptyMarketsState
    ) : (
      <div className="mt-4 space-y-4">
        {visibleMarkets.map((market) => (
          <MarketCard
            key={market.id}
            market={market}
            lang={lang}
            onForecast={handleForecast}
            nowMs={nowMinute}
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
            className="mt-4 rounded-control border border-error bg-error-soft px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-ink"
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
    <div className="min-h-screen overflow-x-hidden bg-night font-sans text-ink antialiased selection:bg-gold/30 selection:text-ink">
      <div className="mx-auto flex min-h-screen w-full max-w-[480px] flex-col bg-night">
        <Header
          lang={lang}
          onToggleLang={handleToggleLang}
          balanceMu={balanceMu}
          modeBadge={modeBadge}
          openForecasts={heroOpenForecasts}
          pointsInPlayMu={heroPointsInPlayMu}
        />

        <main className="flex-1 px-4 pb-[max(2rem,env(safe-area-inset-bottom))] pt-4">
          {outsideTelegram ? (
            <section
              role="status"
              className="mt-4 overflow-hidden rounded-card border border-line bg-card shadow-card"
            >
              <TibebStrip />
              <div className="px-5 py-8 text-center">
                <div
                  aria-hidden="true"
                  className="mx-auto grid h-14 w-14 place-items-center rounded-control border border-gold bg-gold-soft text-gold"
                >
                  <Info className="h-6 w-6" strokeWidth={2.2} />
                </div>
                <h2 className="mt-4 font-display text-[19px] font-semibold leading-snug text-ink">
                  {t.openInTelegramTitle}
                </h2>
                <p className="mt-2 text-[13px] font-medium leading-relaxed text-ink-2">
                  {t.openInTelegramBody}
                </p>
              </div>
            </section>
          ) : (
            <>
              {isLive && live.data && (live.stale || live.error) && (
                <div
                  role="alert"
                  className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-control border border-warning bg-warning-soft px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-ink"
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
                    className="min-h-9 rounded-control border border-warning bg-card px-3 font-display text-[12px] font-bold text-ink transition-colors hover:border-gold"
                  >
                    {t.retry}
                  </button>
                </div>
              )}

              <div
                role="group"
                className="grid grid-cols-3 gap-1 rounded-card border border-line bg-nav p-1 shadow-card"
              >
            <button
              type="button"
              aria-pressed={view === 'markets'}
              onClick={() => handleViewChange('markets')}
              className={cn(
                'inline-flex min-h-11 items-center justify-center gap-2 rounded-control px-2 font-display text-[12px] font-bold leading-tight transition-all duration-150',
                view === 'markets'
                  ? 'nav-active bg-gold-soft text-gold'
                  : 'text-ink-3 hover:bg-inset hover:text-ink',
              )}
            >
              {t.markets}
            </button>

            <button
              type="button"
              aria-pressed={view === 'portfolio'}
              onClick={() => handleViewChange('portfolio')}
              className={cn(
                'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-control px-2 font-display text-[12px] font-bold leading-tight transition-all duration-150',
                view === 'portfolio'
                  ? 'nav-active bg-gold-soft text-gold'
                  : 'text-ink-3 hover:bg-inset hover:text-ink',
              )}
            >
              {t.portfolio}
              {portfolioCount > 0 && (
                <span
                  className={cn(
                    'inline-flex min-h-5 min-w-5 items-center justify-center rounded-full px-1.5 font-display text-[11px] font-bold tabular-nums',
                    view === 'portfolio'
                      ? 'bg-pressed text-gold ring-1 ring-gold/30'
                      : 'bg-gold-soft text-gold ring-1 ring-gold/40',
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
                'inline-flex min-h-11 items-center justify-center gap-2 rounded-control px-2 font-display text-[12px] font-bold leading-tight transition-all duration-150',
                view === 'dashboard'
                  ? 'nav-active bg-gold-soft text-gold'
                  : 'text-ink-3 hover:bg-inset hover:text-ink',
              )}
            >
              {t.dashboard}
            </button>
          </div>

          {view === 'markets' ? (
            <>
              <div
                role="group"
                aria-label={t.categoryRailLabel}
                className="sticky top-0 z-20 -mx-4 border-b border-line bg-night px-4 py-2.5"
              >
                <div className="flex gap-2 overflow-x-auto pb-0.5 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                  <button
                    type="button"
                    aria-pressed={category === 'trending'}
                    onClick={() => handleCategoryChange('trending')}
                    className={cn(
                      'inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-chip border px-4 font-display text-[13px] font-bold transition-all duration-150 active:scale-[0.98]',
                      category === 'trending'
                        ? 'border-gold bg-gold text-on-gold shadow-glow-gold'
                        : 'border-line bg-card text-ink-3 hover:border-line-strong hover:text-ink',
                    )}
                  >
                    <Flame aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.2} />
                    {t.trending}
                  </button>
                  <button
                    type="button"
                    aria-pressed={category === 'all'}
                    onClick={() => handleCategoryChange('all')}
                    className={cn(
                      'inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-chip border px-4 font-display text-[13px] font-bold transition-all duration-150 active:scale-[0.98]',
                      category === 'all'
                        ? 'border-gold bg-gold text-on-gold shadow-glow-gold'
                        : 'border-line bg-card text-ink-3 hover:border-line-strong hover:text-ink',
                    )}
                  >
                    {t.all}
                  </button>
                  {presentCategories.map((option) => {
                    const active = category === option
                    return (
                      <button
                        key={option}
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleCategoryChange(option)}
                        className={cn(
                          'inline-flex min-h-11 shrink-0 items-center justify-center whitespace-nowrap rounded-chip border px-4 font-display text-[13px] font-bold transition-all duration-150 active:scale-[0.98]',
                          active
                            ? 'border-gold bg-gold text-on-gold shadow-glow-gold'
                            : 'border-line bg-card text-ink-3 hover:border-line-strong hover:text-ink',
                        )}
                      >
                        {t[option]}
                      </button>
                    )
                  })}
                </div>
              </div>

              {hotMarkets.length > 0 && (
                <section aria-labelledby="hot-today-heading" className="mt-4">
                  <div className="flex items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="grid h-7 w-7 place-items-center rounded-chip border border-gold/40 bg-gold-soft text-gold"
                    >
                      <Sparkles className="h-3.5 w-3.5" strokeWidth={2.2} />
                    </span>
                    <h2
                      id="hot-today-heading"
                      className="font-display text-[16px] font-bold text-ink"
                    >
                      {t.hotToday}
                    </h2>
                  </div>
                  <HotMarketsCarousel
                    markets={hotMarkets}
                    histories={sparklineHistories}
                    lang={lang}
                    onOpen={handleOpenMarket}
                    onForecast={handleForecast}
                    paused={sheet !== null}
                    nowMs={nowMinute}
                  />
                </section>
              )}

              <MarketSearch
                lang={lang}
                query={searchQuery}
                onQueryChange={setSearchQuery}
                trending={hotMarkets}
                onOpen={handleOpenMarket}
              />

              <section aria-labelledby="all-forecasts-heading" className="mt-5">
                <h2
                  id="all-forecasts-heading"
                  className="font-display text-[16px] font-bold text-ink"
                >
                  {t.allForecasts}
                </h2>
                <div
                  role="group"
                  aria-label={t.markets}
                  className="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 pb-1 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
                >
                {HORIZON_FILTERS.map((filter) => {
                  const label = t[HORIZON_FILTER_KEYS[filter]]
                  const active = horizon === filter
                  return (
                    <button
                      key={filter}
                      type="button"
                      aria-pressed={active}
                      onClick={() => handleHorizonChange(filter)}
                      className={cn(
                        'inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-chip border px-4 font-display text-[13px] font-bold transition-all duration-150 active:scale-[0.98]',
                        active
                          ? 'border-gold bg-pressed text-gold'
                          : 'border-line bg-card text-ink-3 hover:border-line-strong hover:text-ink',
                      )}
                    >
                      {label}
                      <span
                        className={cn(
                          'inline-flex min-h-5 min-w-5 items-center justify-center rounded-full px-1.5 font-display text-[11px] font-bold tabular-nums',
                          active ? 'bg-gold-soft text-gold' : 'bg-inset text-ink-2',
                        )}
                      >
                        {formatInt(horizonCounts[filter])}
                      </span>
                    </button>
                  )
                })}
              </div>

              {isLive && live.data && !(hasSearch && visibleMarkets.length === 0) && (
                <button
                  type="button"
                  onClick={() => {
                    haptic('select')
                    setSuggestOpen(true)
                  }}
                  className="mt-4 flex min-h-12 w-full items-center gap-3 rounded-card border border-line bg-card px-3.5 py-3 text-left shadow-card transition-colors hover:border-gold active:bg-pressed"
                >
                  <span
                    aria-hidden="true"
                    className="grid h-9 w-9 shrink-0 place-items-center rounded-control border border-gold bg-gold-soft text-gold"
                  >
                    <Lightbulb className="h-4 w-4" strokeWidth={2.2} />
                  </span>
                  <span className="min-w-0 flex-1 font-display text-[13px] font-bold text-ink">
                    {t.suggestEntry}
                  </span>
                </button>
              )}

                {marketsContent}
              </section>
            </>
          ) : view === 'portfolio' ? (
            portfolioContent
          ) : (
            dashboardContent
          )}
            </>
          )}

          <footer className="mt-6 flex items-center gap-2 rounded-card border border-line bg-card px-3.5 py-3 text-[11px] leading-relaxed text-ink-2">
            <Info aria-hidden="true" className="h-3.5 w-3.5 shrink-0 self-start text-gold" strokeWidth={2.2} />
            <p className="min-w-0 flex-1">{t.disclaimer}</p>
            <button
              type="button"
              onClick={() => {
                haptic('select')
                setAdminOpen(true)
              }}
              className="shrink-0 self-end rounded-control px-1.5 py-1 font-display text-[11px] font-bold text-ink-3 underline decoration-line-strong underline-offset-2 transition-colors hover:text-gold"
            >
              {t.adminLink}
            </button>
          </footer>
        </main>
      </div>

      {suggestOpen && (
        <SuggestMarketSheet
          lang={lang}
          onClose={() => {
            setSuggestOpen(false)
          }}
        />
      )}

      {adminOpen && (
        <AdminPanel
          lang={lang}
          onClose={() => {
            setAdminOpen(false)
          }}
          onChanged={
            isLive
              ? () => {
                  void live.refresh()
                  void dashboard.refresh()
                }
              : undefined
          }
        />
      )}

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
          <div className="flex min-h-12 items-center gap-2.5 rounded-chip border border-success bg-success-soft px-4 py-2.5 text-ink shadow-card">
            <span
              aria-hidden="true"
              className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-success text-on-yes"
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
