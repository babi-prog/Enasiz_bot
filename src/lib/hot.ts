import type { DictKey } from '../locales/dictionary'
import type { Lang, Market } from '../types/market'
import { parseResolveAt } from './horizon'
import { isValidPriceMu, priceToPercent } from './utils'

export const HOT_MARKET_LIMIT = 5

export function isOpenMarket(market: Market): boolean {
  return !market.live || market.live.status === 'OPEN'
}

function resolveTimestamp(market: Market): number | null {
  const raw = market.resolve_at ?? market.resolves_on
  if (!raw) return null
  const parsed = parseResolveAt(raw)
  return parsed ? parsed.getTime() : null
}

function activityScore(market: Market): number {
  if (typeof market.volume_points === 'number' && Number.isFinite(market.volume_points)) {
    return market.volume_points
  }
  const collateral = market.live?.collateral_mu
  if (typeof collateral === 'number' && Number.isFinite(collateral)) {
    return collateral
  }
  return 0
}

function compareResolve(first: number | null, second: number | null): number {
  if (first === second) return 0
  if (first === null) return 1
  if (second === null) return -1
  return first - second
}

// Exact hot ranking used by the carousel:
// 1. Only open forecasts.
// 2. Short bucket before long bucket.
// 3. Short bucket: earliest valid resolve date first (missing last), then higher
//    activity (volume_points if present, else live collateral_mu, else 0), then id.
// 4. Long bucket: higher activity first, then earliest valid resolve date
//    (missing last), then id.
// 5. Take the first five.
export function rankHotMarkets(markets: Market[], limit = HOT_MARKET_LIMIT): Market[] {
  const ranked = markets.filter(isOpenMarket).map((market) => ({
    market,
    short: market.bucket === 'short',
    resolve: resolveTimestamp(market),
    activity: activityScore(market),
  }))

  ranked.sort((first, second) => {
    if (first.short !== second.short) return first.short ? -1 : 1
    if (first.short) {
      const byResolve = compareResolve(first.resolve, second.resolve)
      if (byResolve !== 0) return byResolve
      if (first.activity !== second.activity) return second.activity - first.activity
    } else {
      if (first.activity !== second.activity) return second.activity - first.activity
      const byResolve = compareResolve(first.resolve, second.resolve)
      if (byResolve !== 0) return byResolve
    }
    return first.market.id.localeCompare(second.market.id)
  })

  return ranked.slice(0, Math.max(0, limit)).map((entry) => entry.market)
}

export function marketYesPercent(market: Market): number | null {
  let price = market.yes_price_mu
  if (price === null && market.live) {
    const { best_bid_mu: bid, best_ask_mu: ask } = market.live
    if (bid !== null && ask !== null) {
      price = Math.round((bid + ask) / 20) * 10
    } else if (bid !== null) {
      price = bid
    } else if (ask !== null) {
      price = ask
    }
  }
  if (price === null || !isValidPriceMu(price)) return null
  return priceToPercent(price)
}

export function formatResolveDate(
  market: Market,
  lang: Lang,
  t: Record<DictKey, string>,
): string | null {
  const raw = market.resolve_at ?? market.resolves_on
  if (!raw) return null
  const date = parseResolveAt(raw)
  if (!date) return null
  const formatted = new Intl.DateTimeFormat(lang === 'am' ? 'am-ET' : 'en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(date)
  return `${t.resolves} ${formatted}`
}
