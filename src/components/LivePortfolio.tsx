import { Check, Info, Wallet, X } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { formatInt } from '../lib/utils'
import type { ApiOrder, ApiPortfolio, ApiPosition, Lang, Market } from '../types/market'

interface LivePortfolioProps {
  portfolio: ApiPortfolio
  positions: ApiPosition[]
  markets: Market[]
  lang: Lang
  stale: boolean
  onCancelOrder?: (order: ApiOrder) => void
  cancellingOrderId?: number | null
}

function marketQuestion(markets: Market[], marketId: number, lang: Lang): string {
  return markets.find((market) => market.live?.numeric_id === marketId)?.question[lang] ?? `#${marketId}`
}

function OrderCard({
  order,
  markets,
  lang,
  stale,
  onCancelOrder,
  cancelling,
}: {
  order: ApiOrder
  markets: Market[]
  lang: Lang
  stale: boolean
  onCancelOrder?: (order: ApiOrder) => void
  cancelling: boolean
}) {
  const t = dictionary[lang]
  const isYes = order.outcome === 'YES'
  const statusTone =
    order.status === 'OPEN'
      ? 'bg-gold/20 text-ink ring-gold/40'
      : order.status === 'FILLED'
        ? 'bg-green/10 text-accent ring-green/20'
        : 'bg-bg text-muted ring-line'
  return (
    <article className="rounded-[24px] border border-line bg-surface p-4 shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]">
      <div className="flex items-start justify-between gap-3">
        <span
          className={`inline-flex min-h-7 items-center gap-1.5 rounded-full px-2.5 py-1 font-display text-[12px] font-bold text-[#fffaf0] ${
            isYes ? 'bg-green ring-1 ring-gold/40' : 'bg-terracotta ring-1 ring-[#fffaf0]/20'
          }`}
        >
          {isYes ? (
            <Check aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.6} />
          ) : (
            <X aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.6} />
          )}
          {order.action} {isYes ? t.yes : t.no}
        </span>
        <span
          className={`inline-flex min-h-7 items-center rounded-full px-2.5 py-1 font-display text-[11px] font-bold uppercase tracking-[0.06em] ring-1 ${statusTone}`}
        >
          {order.status}
        </span>
      </div>
      <h3 className="mt-2.5 font-display text-[16px] font-semibold leading-[1.38] tracking-[-0.015em] text-ink">
        {marketQuestion(markets, order.market_id, lang)}
      </h3>
      {stale && <p className="mt-1 text-[11px] font-semibold text-notext">{t.stale}</p>}
      <dl className="mt-3.5 grid grid-cols-2 gap-2.5">
        <div className="rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5">
          <dt className="text-[11px] font-semibold leading-snug text-muted">{t.price}</dt>
          <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
            {formatInt(order.price_mu)} mu
          </dd>
        </div>
        <div className="rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5">
          <dt className="text-[11px] font-semibold leading-snug text-muted">{t.shares}</dt>
          <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
            {formatInt(order.remaining)} / {formatInt(order.qty)}
          </dd>
        </div>
      </dl>
      {order.status === 'OPEN' && onCancelOrder && (
        <button
          type="button"
          disabled={cancelling}
          onClick={() => onCancelOrder(order)}
          className="mt-3.5 flex min-h-11 w-full items-center justify-center gap-2 rounded-2xl border border-terracotta/50 bg-terracotta/10 px-4 font-display text-[13px] font-bold text-notext transition-colors hover:border-terracotta focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold disabled:cursor-not-allowed disabled:opacity-60"
        >
          {cancelling && (
            <span
              aria-hidden="true"
              className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-terracotta/30 border-t-terracotta"
            />
          )}
          {cancelling ? t.cancelling : t.cancel}
        </button>
      )}
    </article>
  )
}

export function LivePortfolio({
  portfolio,
  positions,
  markets,
  lang,
  stale,
  onCancelOrder,
  cancellingOrderId = null,
}: LivePortfolioProps) {
  const t = dictionary[lang]
  const visiblePositions = positions.filter(
    (position) =>
      position.yes_qty > 0 ||
      position.no_qty > 0 ||
      position.reserved_yes > 0 ||
      position.reserved_no > 0,
  )
  const orders = [...portfolio.orders].sort((first, second) => second.id - first.id)

  if (visiblePositions.length === 0 && orders.length === 0) {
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
    <div className="mt-4 space-y-5">
      {visiblePositions.length > 0 && (
        <section aria-label={t.portfolio} className="space-y-3">
          {visiblePositions.map((position) => {
            const market = markets.find((item) => item.live?.numeric_id === position.market_id)
            const yesPrice = market?.yes_price_mu
            return (
              <article
                key={position.market_id}
                className="relative overflow-hidden rounded-[24px] border border-line bg-surface p-4 shadow-[0_14px_32px_-24px_rgba(36,26,16,0.45)]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex min-h-7 items-center rounded-full bg-green/10 px-2.5 py-1 font-display text-[11px] font-bold uppercase tracking-[0.06em] text-accent ring-1 ring-green/20">
                    {market?.live?.status ?? '—'}
                  </span>
                  {yesPrice == null ? (
                    <span className="text-[11px] font-semibold text-muted">{t.noTrades}</span>
                  ) : (
                    <span className="font-display text-[12px] font-bold tabular-nums text-ink">
                      {t.yes} {formatInt(yesPrice)} mu
                    </span>
                  )}
                </div>
                <h3 className="mt-2.5 font-display text-[17px] font-semibold leading-[1.38] tracking-[-0.015em] text-ink">
                  {marketQuestion(markets, position.market_id, lang)}
                </h3>
                {stale && <p className="mt-1 text-[11px] font-semibold text-notext">{t.stale}</p>}
                <dl className="mt-4 grid grid-cols-2 gap-2.5">
                  <div className="min-w-0 rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5">
                    <dt className="text-[11px] font-semibold leading-snug text-muted">
                      {t.yesShares}
                    </dt>
                    <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                      {formatInt(position.yes_qty)}
                    </dd>
                  </div>
                  <div className="min-w-0 rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5">
                    <dt className="text-[11px] font-semibold leading-snug text-muted">
                      {t.noShares}
                    </dt>
                    <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                      {formatInt(position.no_qty)}
                    </dd>
                  </div>
                  <div className="min-w-0 rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5">
                    <dt className="text-[11px] font-semibold leading-snug text-muted">
                      {t.reservedYes}
                    </dt>
                    <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                      {formatInt(position.reserved_yes)}
                    </dd>
                  </div>
                  <div className="min-w-0 rounded-2xl border border-line/70 bg-bg/60 px-3 py-2.5">
                    <dt className="text-[11px] font-semibold leading-snug text-muted">
                      {t.reservedNo}
                    </dt>
                    <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                      {formatInt(position.reserved_no)}
                    </dd>
                  </div>
                </dl>
              </article>
            )
          })}
        </section>
      )}

      {orders.length > 0 && (
        <section aria-label={t.openOrders} className="space-y-3">
          <div className="flex items-center gap-2">
            <Info aria-hidden="true" className="h-4 w-4 text-gold" strokeWidth={2.2} />
            <h2 className="font-display text-[14px] font-bold text-ink">{t.openOrders}</h2>
          </div>
          {orders.map((order) => (
            <OrderCard
              key={order.id}
              order={order}
              markets={markets}
              lang={lang}
              stale={stale}
              onCancelOrder={onCancelOrder}
              cancelling={cancellingOrderId === order.id}
            />
          ))}
        </section>
      )}
    </div>
  )
}
