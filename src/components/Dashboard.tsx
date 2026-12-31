import { Check, Info, Wallet, X } from 'lucide-react'
import { dictionary, type DictKey } from '../locales/dictionary'
import type { useDashboardData } from '../lib/useDashboard'
import {
  bpsWholePercent,
  formatBpsPercent,
  formatInt,
  formatMuDelta,
  splitMu,
} from '../lib/utils'
import type { ApiHistoryResult, ApiSuggestedMarket, Lang } from '../types/market'
import { LiveStatus } from './LiveStatus'
import { ReentryCard } from './ReentryCard'
import { TibebStrip } from './TibebStrip'

function ledgerKindKey(kind: string): DictKey {
  switch (kind) {
    case 'welcome_grant':
      return 'ledgerWelcomeGrant'
    case 'demo_deposit':
      return 'ledgerDemoDeposit'
    case 'order_reserved':
      return 'ledgerOrderReserved'
    case 'order_released':
      return 'ledgerOrderReleased'
    case 'result_payment':
      return 'ledgerResultPayment'
    default:
      return 'ledgerAdjustment'
  }
}

function resultTextKey(item: ApiHistoryResult): DictKey {
  if (item.result === 'void' || item.correct === null) return 'resultVoid'
  return item.correct ? 'resultCorrect' : 'resultNotCorrect'
}

function bucketRangeLabel(lowerBps: number, upperBps: number, bucket: number): string {
  const lower = bpsWholePercent(lowerBps)
  const upper = bpsWholePercent(upperBps)
  return bucket >= 9 ? `${lower}–${upper}%` : `${lower}–<${upper}%`
}

function exactBalanceText(mu: number, pointsLabel: string): string {
  const split = splitMu(mu)
  return `${formatInt(split.points)} ${pointsLabel} + ${formatInt(split.remainder_mu)} mu`
}

interface DashboardProps {
  lang: Lang
  state: ReturnType<typeof useDashboardData>
  reentryDismissed: boolean
  onDismissReentry: () => void
  onForecastAgain: (market: ApiSuggestedMarket) => void
}

export function Dashboard({
  lang,
  state,
  reentryDismissed,
  onDismissReentry,
  onForecastAgain,
}: DashboardProps) {
  const t = dictionary[lang]
  const {
    data,
    loading,
    refreshing,
    error,
    loadingMoreHistory,
    loadingMoreLedger,
    historyLoadError,
    ledgerLoadError,
    refresh,
    loadMoreHistory,
    loadMoreLedger,
  } = state

  if (loading && !data) {
    return <LiveStatus lang={lang} kind="loading" loadingLabel={t.loadingDashboard} />
  }
  if (error && !data) {
    return (
      <LiveStatus
        lang={lang}
        kind="error"
        errorLabel={t.dashboardLoadError}
        detail={error}
        onRetry={() => {
          void refresh()
        }}
      />
    )
  }
  if (!data) return null

  const { dashboard, history, ledger } = data
  const balance = splitMu(dashboard.balance.balance_mu)
  const reserved = splitMu(dashboard.reserved_mu)
  const stats = dashboard.stats
  const accuracyBps = stats.accuracy_bps

  return (
    <div className="mt-4 space-y-5">
      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-error bg-error-soft px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-ink"
        >
          <span className="min-w-0 flex-1">
            {t.dashboardLoadError}
            {` · ${error}`}
          </span>
          <button
            type="button"
            disabled={refreshing}
            onClick={() => {
              void refresh()
            }}
            className="min-h-9 rounded-control border border-error bg-card px-3 font-display text-[12px] font-bold text-ink transition-colors hover:border-gold disabled:cursor-not-allowed disabled:border-line disabled:bg-inset disabled:text-ink-3"
          >
            {t.retry}
          </button>
        </div>
      )}

      {dashboard.latest_result && !reentryDismissed && (
        <ReentryCard
          result={dashboard.latest_result}
          suggestedMarket={dashboard.suggested_market}
          lang={lang}
          onForecastAgain={onForecastAgain}
          onDismiss={onDismissReentry}
        />
      )}

      <section className="overflow-hidden rounded-card border border-line bg-card shadow-card">
        <TibebStrip />
        <div className="p-4">
          <div className="relative overflow-hidden rounded-card border border-gold bg-gold-soft px-4 py-4 text-ink shadow-card">
            <div
              aria-hidden="true"
              className="pointer-events-none absolute -right-6 -top-10 h-28 w-28 rotate-45 rounded-card border-[10px] border-gold/20"
            />
            <div className="relative flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
              <div className="min-w-0">
                <div className="text-[11px] font-bold leading-none text-gold">
                  {t.balance}
                </div>
                <div className="mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                  <span className="font-display text-[34px] font-bold leading-none text-gold tabular-nums">
                    {formatInt(balance.points)}
                  </span>
                  <span className="text-[13px] font-semibold text-ink-2">{t.points}</span>
                </div>
                <div className="mt-2 text-[12px] font-semibold text-ink-2">
                  {t.remainderLabel}:{' '}
                  <span className="font-display font-bold tabular-nums text-gold">
                    {formatInt(balance.remainder_mu)} mu
                  </span>
                </div>
              </div>
              <div className="rounded-control border border-gold bg-inset px-3 py-2.5 text-right">
                <div className="text-[10px] font-bold text-gold">
                  {t.reserved}
                </div>
                <div className="mt-1 text-[12px] font-bold tabular-nums text-ink">
                  {formatInt(reserved.points)} {t.points}
                </div>
                <div className="mt-0.5 text-[11px] font-semibold tabular-nums text-ink-2">
                  + {formatInt(reserved.remainder_mu)} mu
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section aria-labelledby="dashboard-positions-heading" className="space-y-3">
        <div className="flex items-center gap-2">
          <Wallet aria-hidden="true" className="h-4 w-4 text-gold" strokeWidth={2.2} />
          <h2
            id="dashboard-positions-heading"
            className="font-display text-[15px] font-bold text-ink"
          >
            {t.openPositions}
          </h2>
        </div>
        {dashboard.positions.length === 0 ? (
          <p className="rounded-card border border-dashed border-line-strong bg-card px-4 py-5 text-center text-[13px] font-medium text-ink-2">
            {t.noOpenPositions}
          </p>
        ) : (
          dashboard.positions.map((position) => (
            <article
              key={position.market_id}
              className="rounded-card border border-line bg-card p-4 shadow-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex min-h-7 items-center rounded-chip border border-gold bg-gold-soft px-2.5 py-1 font-display text-[11px] font-bold text-gold">
                  {t.estimated}
                </span>
                <span className="font-display text-[12px] font-bold tabular-nums text-ink">
                  {position.yes_price_mu === null
                    ? '—'
                    : `${t.yes} ${formatInt(position.yes_price_mu)} mu`}
                </span>
              </div>
              <h3 className="mt-2.5 font-display text-[16px] font-semibold leading-[1.38] text-ink">
                {position.question}
              </h3>
              <dl className="mt-3.5 grid grid-cols-2 gap-2.5">
                <div className="rounded-control border border-line bg-inset px-3 py-2.5">
                  <dt className="text-[11px] font-semibold leading-snug text-ink-2">
                    {t.yesShares}
                  </dt>
                  <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                    {formatInt(position.yes_qty)}
                  </dd>
                </div>
                <div className="rounded-control border border-line bg-inset px-3 py-2.5">
                  <dt className="text-[11px] font-semibold leading-snug text-ink-2">
                    {t.noShares}
                  </dt>
                  <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                    {formatInt(position.no_qty)}
                  </dd>
                </div>
                <div className="rounded-control border border-line bg-inset px-3 py-2.5">
                  <dt className="text-[11px] font-semibold leading-snug text-ink-2">
                    {t.reservedYes}
                  </dt>
                  <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                    {formatInt(position.reserved_yes)}
                  </dd>
                </div>
                <div className="rounded-control border border-line bg-inset px-3 py-2.5">
                  <dt className="text-[11px] font-semibold leading-snug text-ink-2">
                    {t.reservedNo}
                  </dt>
                  <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                    {formatInt(position.reserved_no)}
                  </dd>
                </div>
              </dl>
              <div className="mt-3 flex flex-wrap items-baseline justify-between gap-2 rounded-control border border-line bg-inset px-3 py-2.5">
                <span className="text-[11px] font-semibold text-ink-2">
                  {t.estimatedValue}
                </span>
                <span className="font-display text-[15px] font-bold tabular-nums text-ink">
                  {position.estimated_value_mu === null
                    ? '—'
                    : `${formatInt(position.estimated_value_mu)} mu`}
                </span>
              </div>
            </article>
          ))
        )}
      </section>

      <section aria-labelledby="dashboard-orders-heading" className="space-y-3">
        <div className="flex items-center gap-2">
          <Info aria-hidden="true" className="h-4 w-4 text-gold" strokeWidth={2.2} />
          <h2
            id="dashboard-orders-heading"
            className="font-display text-[15px] font-bold text-ink"
          >
            {t.openOrdersTitle}
          </h2>
        </div>
        {dashboard.open_orders.length === 0 ? (
          <p className="rounded-card border border-dashed border-line-strong bg-card px-4 py-5 text-center text-[13px] font-medium text-ink-2">
            {t.noOpenOrders}
          </p>
        ) : (
          dashboard.open_orders.map((order) => (
            <article
              key={order.id}
              className="rounded-card border border-line bg-card p-4 shadow-card"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span
                  className={`inline-flex min-h-7 items-center gap-1.5 rounded-chip px-2.5 py-1 font-display text-[12px] font-bold ${
                    order.side === 'yes'
                      ? 'bg-yes text-on-yes'
                      : 'bg-no text-on-no'
                  }`}
                >
                  {order.side === 'yes' ? (
                    <Check aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.6} />
                  ) : (
                    <X aria-hidden="true" className="h-3.5 w-3.5" strokeWidth={2.6} />
                  )}
                  {t[order.side]}
                </span>
                <span className="inline-flex min-h-7 items-center rounded-chip border border-gold/40 bg-gold-soft px-2.5 py-1 font-display text-[11px] font-bold text-gold">
                  {order.action === 'sell' ? t.sellShares : t.actionForecast}
                </span>
              </div>
              <h3 className="mt-2.5 font-display text-[16px] font-semibold leading-[1.38] text-ink">
                {order.question}
              </h3>
              <dl className="mt-3.5 grid grid-cols-2 gap-2.5">
                <div className="rounded-control border border-line bg-inset px-3 py-2.5">
                  <dt className="text-[11px] font-semibold leading-snug text-ink-2">
                    {t.price}
                  </dt>
                  <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                    {formatInt(order.price_mu)} mu
                  </dd>
                </div>
                <div className="rounded-control border border-line bg-inset px-3 py-2.5">
                  <dt className="text-[11px] font-semibold leading-snug text-ink-2">
                    {t.shares}
                  </dt>
                  <dd className="mt-1 font-display text-[15px] font-bold tabular-nums text-ink">
                    {formatInt(order.remaining)} / {formatInt(order.qty)}
                  </dd>
                </div>
              </dl>
              <div className="mt-3 flex flex-wrap items-baseline justify-between gap-2 rounded-control border border-line bg-inset px-3 py-2.5">
                <span className="text-[11px] font-semibold text-ink-2">
                  {t.reserved}
                </span>
                <span className="font-display text-[13px] font-bold tabular-nums text-ink">
                  {formatInt(order.reserved_mu)} mu
                </span>
              </div>
              <p className="mt-2 text-[11px] font-medium text-ink-3">{order.created_at}</p>
            </article>
          ))
        )}
      </section>

      <section
        aria-labelledby="dashboard-stats-heading"
        className="overflow-hidden rounded-card border border-line bg-card p-4 shadow-card"
      >
        <h2
          id="dashboard-stats-heading"
          className="font-display text-[15px] font-bold text-ink"
        >
          {t.resultsAndStats}
        </h2>
        <div className="mt-3 rounded-card border border-line bg-inset p-3.5">
          <div className="text-[11px] font-bold text-ink-2">
            {t.accuracy}
          </div>
          {stats.resolved === 0 || accuracyBps === null ? (
            <p className="mt-1.5 font-display text-[20px] font-semibold leading-snug text-ink">
              {t.noResultsYet}
            </p>
          ) : (
            <p className="mt-1.5 font-display text-[30px] font-bold leading-none tabular-nums text-success">
              {formatBpsPercent(accuracyBps)}
            </p>
          )}
          <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-[12px] font-semibold text-ink-2">
            <span>
              {t.resolvedCount}:{' '}
              <strong className="font-display tabular-nums text-ink">
                {formatInt(stats.resolved)}
              </strong>
            </span>
            <span>
              {t.correctCount}:{' '}
              <strong className="font-display tabular-nums text-ink">
                {formatInt(stats.correct)}
              </strong>
            </span>
          </div>
        </div>

        <dl className="mt-3 grid grid-cols-2 gap-2.5">
          <div className="rounded-control border border-line bg-inset px-3 py-2.5">
            <dt className="text-[11px] font-semibold leading-snug text-ink-2">
              {t.currentStreak}
            </dt>
            <dd className="mt-1 font-display text-[20px] font-bold tabular-nums text-ink">
              {formatInt(stats.streak)}
            </dd>
          </div>
          <div className="rounded-control border border-line bg-inset px-3 py-2.5">
            <dt className="text-[11px] font-semibold leading-snug text-ink-2">
              {t.bestStreak}
            </dt>
            <dd className="mt-1 font-display text-[20px] font-bold tabular-nums text-ink">
              {formatInt(stats.best_streak)}
            </dd>
          </div>
        </dl>

        <div className="mt-4">
          <h3 className="font-display text-[13px] font-bold text-ink">{t.calibration}</h3>
          <div className="mt-2 overflow-x-auto rounded-control border border-line/70">
            <table className="w-full min-w-[400px] border-collapse text-left text-[11px]">
              <thead className="bg-inset text-ink-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-bold">
                    {t.priceBand}
                  </th>
                  <th scope="col" className="px-2 py-2 text-right font-bold">
                    {t.forecastCount}
                  </th>
                  <th scope="col" className="px-2 py-2 text-right font-bold">
                    {t.avgEntryPrice}
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-bold">
                    {t.observedRate}
                  </th>
                </tr>
              </thead>
              <tbody>
                {stats.calibration.map((bucket) => (
                  <tr key={bucket.bucket} className="border-t border-line/70">
                    <th
                      scope="row"
                      className="whitespace-nowrap px-3 py-2 text-left font-semibold tabular-nums text-ink"
                    >
                      {bucketRangeLabel(bucket.lower_bps, bucket.upper_bps, bucket.bucket)}
                    </th>
                    <td className="px-2 py-2 text-right tabular-nums text-ink">
                      {formatInt(bucket.count)}
                    </td>
                    <td className="px-2 py-2 text-right tabular-nums text-ink">
                      {bucket.avg_entry_bps === null
                        ? '—'
                        : formatBpsPercent(bucket.avg_entry_bps)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-ink">
                      {bucket.observed_bps === null
                        ? '—'
                        : formatBpsPercent(bucket.observed_bps)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section aria-labelledby="dashboard-history-heading" className="space-y-3">
        <h2
          id="dashboard-history-heading"
          className="font-display text-[15px] font-bold text-ink"
        >
          {t.history}
        </h2>
        {history.length === 0 ? (
          <p className="rounded-card border border-dashed border-line-strong bg-card px-4 py-5 text-center text-[13px] font-medium text-ink-2">
            {t.noHistoryYet}
          </p>
        ) : (
          history.map((item) => (
            <article
              key={`${item.kind}:${item.id}`}
              className="rounded-card border border-line bg-card p-4 shadow-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex min-h-7 items-center rounded-chip border border-gold/40 bg-gold-soft px-2.5 py-1 font-display text-[11px] font-bold text-gold">
                  {item.kind === 'result'
                    ? t.resultLabel
                    : item.action === 'sell'
                      ? t.actionReduced
                      : t.actionForecast}
                </span>
                <span className="text-[11px] font-medium text-ink-3">{item.created_at}</span>
              </div>
              <h3 className="mt-2.5 font-display text-[16px] font-semibold leading-[1.38] text-ink">
                {item.question}
              </h3>
              {item.kind === 'result' ? (
                <p className="mt-2 text-[12px] font-semibold leading-relaxed text-ink-2">
                  {t.yourForecast}: <span className="text-ink">{t[item.side]}</span>
                  {' · '}
                  {t.resultLabel}:{' '}
                  <span className="text-ink">{t[resultTextKey(item)]}</span>
                  {' · '}
                  {t.price}:{' '}
                  <span className="tabular-nums text-ink">
                    {formatInt(item.entry_price_mu)} mu
                  </span>
                </p>
              ) : (
                <p className="mt-2 text-[12px] font-semibold leading-relaxed text-ink-2">
                  <span className="text-ink">{t[item.side]}</span>
                  {' · '}
                  <span className="tabular-nums text-ink">{formatInt(item.qty)}</span>{' '}
                  {t.shares}
                  {' · '}
                  {t.price}:{' '}
                  <span className="tabular-nums text-ink">
                    {formatInt(item.price_mu)} mu
                  </span>
                  {' · '}
                  <span className="tabular-nums text-ink">
                    {formatInt(item.amount_mu)} mu
                  </span>
                </p>
              )}
            </article>
          ))
        )}
        {historyLoadError && (
          <p
            role="alert"
            className="rounded-control border border-error bg-error-soft px-3.5 py-3 text-[12px] font-semibold text-ink"
          >
            {t.loadMoreError} {historyLoadError}
          </p>
        )}
        {data.historyNextCursor && (
          <button
            type="button"
            disabled={loadingMoreHistory}
            onClick={() => {
              void loadMoreHistory()
            }}
            className="flex min-h-11 w-full items-center justify-center rounded-control border border-line bg-card px-4 font-display text-[13px] font-bold text-ink transition-colors hover:border-gold disabled:cursor-not-allowed disabled:border-line disabled:bg-inset disabled:text-ink-3"
          >
            {loadingMoreHistory ? t.loadingMore : t.loadMore}
          </button>
        )}
      </section>

      <section aria-labelledby="dashboard-ledger-heading" className="space-y-3">
        <h2
          id="dashboard-ledger-heading"
          className="font-display text-[15px] font-bold text-ink"
        >
          {t.ledger}
        </h2>
        {ledger.length === 0 ? (
          <p className="rounded-card border border-dashed border-line-strong bg-card px-4 py-5 text-center text-[13px] font-medium text-ink-2">
            {t.noLedger}
          </p>
        ) : (
          ledger.map((item) => (
            <article
              key={item.id}
              className="rounded-card border border-line bg-card px-4 py-3 shadow-card"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="font-display text-[13px] font-bold text-ink">
                  {t[ledgerKindKey(item.kind)]}
                </span>
                <span
                  className={`font-display text-[14px] font-bold tabular-nums ${
                    item.delta_mu >= 0 ? 'text-success' : 'text-ink-2'
                  }`}
                >
                  {formatMuDelta(item.delta_mu)}
                </span>
              </div>
              <p className="mt-1 text-[11px] font-medium text-ink-3">{item.created_at}</p>
              <p className="mt-1.5 text-[12px] font-semibold text-ink-2">
                {t.balanceAfter}:{' '}
                <span className="tabular-nums text-ink">
                  {exactBalanceText(item.balance_after_mu, t.points)}
                </span>
              </p>
            </article>
          ))
        )}
        {ledgerLoadError && (
          <p
            role="alert"
            className="rounded-control border border-error bg-error-soft px-3.5 py-3 text-[12px] font-semibold text-ink"
          >
            {t.loadMoreError} {ledgerLoadError}
          </p>
        )}
        {data.ledgerNextCursor && (
          <button
            type="button"
            disabled={loadingMoreLedger}
            onClick={() => {
              void loadMoreLedger()
            }}
            className="flex min-h-11 w-full items-center justify-center rounded-control border border-line bg-card px-4 font-display text-[13px] font-bold text-ink transition-colors hover:border-gold disabled:cursor-not-allowed disabled:border-line disabled:bg-inset disabled:text-ink-3"
          >
            {loadingMoreLedger ? t.loadingMore : t.loadMore}
          </button>
        )}
      </section>
    </div>
  )
}
