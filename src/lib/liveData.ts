import {
  fetchBalance,
  fetchMarketBook,
  fetchMarkets,
  fetchPortfolio,
  fetchPositions,
  getAccountId,
} from './api'
import type { ApiBook, ApiMarket, ApiPortfolio, ApiPosition, Market } from '../types/market'

export interface LiveSnapshot {
  account_id: number
  markets: Market[]
  balance_mu: number
  positions: ApiPosition[]
  portfolio: ApiPortfolio
  fetched_at_ms: number
}

export function mapLiveMarket(api: ApiMarket, book: ApiBook, fetchedAtMs: number): Market {
  const mmQuoting =
    book.bids.some((level) => level.orders.some((order) => order.is_bot)) ||
    book.asks.some((level) => level.orders.some((order) => order.is_bot))
  const bestBid = book.bids[0]?.price_mu ?? null
  const bestAsk = book.asks[0]?.price_mu ?? null
  const lastTrade = book.last_trade_yes_price_mu
  const buyYes = bestAsk
  const buyNo = bestBid !== null ? 1000 - bestBid : null
  return {
    id: String(api.id),
    category: api.category ?? undefined,
    question: { en: api.question, am: api.question },
    source: api.resolution_source,
    resolve_at: api.resolve_at,
    bucket: api.bucket,
    yes_price_mu: book.last_trade_yes_price_mu,
    featured: false,
    mm_quoting: mmQuoting,
    book: {
      bids: book.bids.map((level) => ({ price_mu: level.price_mu, shares: level.qty })),
      asks: book.asks.map((level) => ({ price_mu: level.price_mu, shares: level.qty })),
    },
    live: {
      numeric_id: api.id,
      status: api.status,
      resolution: api.resolution,
      fallback_source: api.fallback_source,
      collateral_mu: api.collateral_mu,
      created_at: api.created_at,
      resolved_at: api.resolved_at,
      last_trade_yes_price_mu: lastTrade,
      best_bid_mu: bestBid,
      best_ask_mu: bestAsk,
      buy_yes_price_mu: buyYes,
      buy_no_price_mu: buyNo,
      fetched_at_ms: fetchedAtMs,
    },
  }
}

export async function loadLiveSnapshot(): Promise<LiveSnapshot> {
  const accountId = getAccountId()
  if (accountId === null) throw new Error('not authenticated')

  const [rawMarkets, portfolio, balance, positions] = await Promise.all([
    fetchMarkets(),
    fetchPortfolio(),
    fetchBalance(),
    fetchPositions(),
  ])
  if (
    portfolio.account_id !== accountId ||
    balance.account_id !== accountId ||
    positions.account_id !== accountId
  ) {
    throw new Error('account mismatch')
  }
  const fetchedAtMs = Date.now()
  const books = await Promise.all(rawMarkets.map((market) => fetchMarketBook(market.id)))
  const markets = rawMarkets.map((market, index) => mapLiveMarket(market, books[index], fetchedAtMs))
  return {
    account_id: accountId,
    markets,
    balance_mu: balance.balance_mu,
    positions: positions.positions,
    portfolio,
    fetched_at_ms: fetchedAtMs,
  }
}
