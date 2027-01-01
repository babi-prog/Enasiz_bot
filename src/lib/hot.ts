import type { DictKey } from '../locales/dictionary'
import type { Lang, Market, Side } from '../types/market'
import { isClosingSoon } from './closingSoon'
import { parseResolveAt } from './horizon'
import { isValidPriceMu, priceToPercent, RETURN_PER_SHARE_MU } from './utils'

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

// Exact hot ranking used by the carousel and Trending chip:
// 1. Only open forecasts.
// 2. Closing-soon (resolves within 48 hours) first.
// 3. Short bucket before long bucket.
// 4. Short bucket: earliest valid resolve date first (missing last), then higher
//    activity (volume_points if present, else live collateral_mu, else 0), then id.
// 5. Long bucket: higher activity first, then earliest valid resolve date
//    (missing last), then id.
// 6. Take the first five.
export function rankHotMarkets(markets: Market[], limit = HOT_MARKET_LIMIT): Market[] {
  const ranked = markets.filter(isOpenMarket).map((market) => ({
    market,
    closingSoon: isClosingSoon(market),
    short: market.bucket === 'short',
    resolve: resolveTimestamp(market),
    activity: activityScore(market),
  }))

  ranked.sort((first, second) => {
    if (first.closingSoon !== second.closingSoon) return first.closingSoon ? -1 : 1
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

// Best ask the user would pay for a side in live mode: buy_yes_price_mu is the
// best YES ask and buy_no_price_mu is the complement of the best YES bid (the
// best NO ask), matching the prices OrderSheet charges. Mock markets have no
// live best-ask field, so they intentionally return null rather than inventing
// a multiplier from last price or midpoint.
export function marketSideAskMu(market: Market, side: Side): number | null {
  if (!market.live) return null
  const ask = side === 'yes' ? market.live.buy_yes_price_mu : market.live.buy_no_price_mu
  return ask !== null && isValidPriceMu(ask) ? ask : null
}

export function marketSideHasQuote(market: Market, side: Side): boolean {
  if (market.live) return marketSideAskMu(market, side) !== null
  const yesPrice = market.yes_price_mu
  if (yesPrice === null) return false
  const price = side === 'yes' ? yesPrice : 1000 - yesPrice
  return isValidPriceMu(price)
}

export function marketSideMultiplier(market: Market, side: Side): string | null {
  const ask = marketSideAskMu(market, side)
  if (ask === null) return null
  return `${(RETURN_PER_SHARE_MU / ask).toFixed(2)}x`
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
