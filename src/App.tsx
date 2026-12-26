import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, Info } from 'lucide-react'
import { Header } from './components/Header'
import { MarketCard } from './components/MarketCard'
import { OrderSheet } from './components/OrderSheet'
import { Portfolio } from './components/Portfolio'
import { MARKETS } from './data/markets'
import { dictionary, type DictKey } from './locales/dictionary'
import { WebApp } from './lib/telegram'
import { cn, formatInt, haptic, WELCOME_GRANT_MU } from './lib/utils'
import type { Category, Lang, Market, Position, Quote, Side } from './types/market'

type CategoryFilter = 'all' | Category
type View = 'markets' | 'portfolio'
type Toast = { id: number; key: DictKey }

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
  const [lang, setLang] = useState<Lang>(detectInitialLang)
  const [category, setCategory] = useState<CategoryFilter>('all')
  const [view, setView] = useState<View>('markets')
  const [balanceMu, setBalanceMu] = useState(WELCOME_GRANT_MU)
  const [positions, setPositions] = useState<Position[]>([])
  const [sheet, setSheet] = useState<{ market: Market; side: Side } | null>(null)
  const [toast, setToast] = useState<Toast | null>(null)
  const toastIdRef = useRef(0)

  const t = dictionary[lang]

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
    setSheet(null)
  }, [])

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
    haptic('select')
    setSheet({ market, side })
  }

  function handleConfirm(side: Side, quote: Quote) {
    if (!sheet) return
    if (!Number.isSafeInteger(quote.cost_mu) || quote.cost_mu <= 0 || quote.cost_mu > balanceMu) return

    const position: Position = {
      id: createPositionId(),
      market_id: sheet.market.id,
      side,
      created_at: Date.now(),
      ...quote,
    }

    setBalanceMu((previous) => previous - quote.cost_mu)
    setPositions((previous) => [position, ...previous])
    setSheet(null)
    haptic('success')
    toastIdRef.current += 1
    setToast({ id: toastIdRef.current, key: 'success' })
  }

  const filteredMarkets = MARKETS.filter(
    (market) => category === 'all' || market.category === category,
  )
  const orderedMarkets = [...filteredMarkets].sort(
    (first, second) => Number(second.featured) - Number(first.featured),
  )

  return (
    <div className="min-h-screen overflow-x-hidden bg-bg font-sans text-ink antialiased selection:bg-gold/30 selection:text-ink">
      <div className="mx-auto flex min-h-screen w-full max-w-[480px] flex-col bg-bg shadow-[0_0_80px_rgba(36,26,16,0.10)]">
        <Header lang={lang} onToggleLang={handleToggleLang} balanceMu={balanceMu} />

        <main className="flex-1 px-4 pb-[max(2rem,env(safe-area-inset-bottom))] pt-4">
          <div
            role="group"
            className="grid grid-cols-2 gap-1 rounded-2xl border border-line bg-surface p-1 shadow-[0_10px_24px_-20px_rgba(36,26,16,0.45)]"
          >
            <button
              type="button"
              aria-pressed={view === 'markets'}
              onClick={() => handleViewChange('markets')}
              className={cn(
                'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 font-display text-[13px] font-bold transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold',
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
                'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 font-display text-[13px] font-bold transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold',
                view === 'portfolio'
                  ? 'bg-green text-[#fffaf0] shadow-[0_8px_16px_-10px_rgba(8,77,41,0.85)] ring-1 ring-gold/40'
                  : 'text-muted hover:bg-bg/70 hover:text-ink',
              )}
            >
              {t.portfolio}
              {positions.length > 0 && (
                <span
                  className={cn(
                    'inline-flex min-h-5 min-w-5 items-center justify-center rounded-full px-1.5 font-display text-[11px] font-bold tabular-nums',
                    view === 'portfolio'
                      ? 'bg-[#fffaf0]/15 text-gold ring-1 ring-gold/30'
                      : 'bg-gold/20 text-ink ring-1 ring-gold/40',
                  )}
                >
                  {formatInt(positions.length)}
                </span>
              )}
            </button>
          </div>

          {view === 'markets' ? (
            <>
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

              {orderedMarkets.length === 0 ? (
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
              )}
            </>
          ) : (
            <Portfolio positions={positions} markets={MARKETS} lang={lang} />
          )}

          <footer className="mt-6 flex items-start gap-2 rounded-2xl border border-line/70 bg-surface/60 px-3.5 py-3 text-[11px] leading-relaxed text-muted">
            <Info aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" strokeWidth={2.2} />
            <p>{t.disclaimer}</p>
          </footer>
        </main>
      </div>

      <OrderSheet
        key={sheet ? `${sheet.market.id}:${sheet.side}` : 'closed'}
        market={sheet?.market ?? null}
        initialSide={sheet?.side ?? 'yes'}
        lang={lang}
        balanceMu={balanceMu}
        onClose={handleCloseSheet}
        onConfirm={handleConfirm}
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
