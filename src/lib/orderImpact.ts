import type { Market, Side } from '../types/market'
import {
  MU_PER_POINT,
  complementPrice,
  formatInt,
  isValidPriceMu,
  priceToPercent,
  quoteForecast,
} from './quoteMath.ts'

export interface OrderImpact {
  askMu: number
  impliedPercent: number
  shares: number
  costMu: number
  remainderMu: number
  payoutMu: number
  profitMu: number
  askQty: number | null
  depthShortfall: number | null
  belowOneShare: boolean
}

// Quantity resting at the exact best ask the sheet charges for a side.
// Live book asks are YES-term levels: a YES buy takes asks at ask_mu; a NO buy
// takes bids at (1000 - ask_mu). Mock markets have no live execution quote, so
// they intentionally expose no depth rather than inventing it.
export function marketBestAskQuantity(
  market: Market,
  side: Side,
  askMu: number,
): number | null {
  if (!market.live || !isValidPriceMu(askMu)) return null
  const level =
    side === 'yes'
      ? market.book.asks.find((entry) => entry.price_mu === askMu)
      : market.book.bids.find((entry) => entry.price_mu === complementPrice(askMu))
  if (!level) return null
  return Number.isSafeInteger(level.shares) && level.shares >= 0 ? level.shares : null
}

// Integer-mu order impact using the same quoteForecast math the order submit
// path uses: floor(stake_mu / ask_mu) shares, only cost_mu leaves the balance,
// each share that is correct returns 1000 mu, and net change is return - cost.
export function computeOrderImpact(
  stakeMu: number,
  askMu: number,
  askQty: number | null,
): OrderImpact | null {
  if (!Number.isSafeInteger(stakeMu) || stakeMu <= 0 || !isValidPriceMu(askMu)) return null
  const impliedPercent = priceToPercent(askMu)
  if (impliedPercent === null) return null
  const safeQty =
    askQty !== null && Number.isSafeInteger(askQty) && askQty >= 0 ? askQty : null
  const quote = quoteForecast(stakeMu, askMu)
  if (quote === null) {
    return {
      askMu,
      impliedPercent,
      shares: 0,
      costMu: 0,
      remainderMu: stakeMu,
      payoutMu: 0,
      profitMu: 0,
      askQty: safeQty,
      depthShortfall: null,
      belowOneShare: true,
    }
  }
  return {
    askMu,
    impliedPercent,
    shares: quote.shares,
    costMu: quote.cost_mu,
    remainderMu: quote.remainder_mu,
    payoutMu: quote.return_mu,
    profitMu: quote.profit_mu,
    askQty: safeQty,
    depthShortfall:
      safeQty !== null && quote.shares > safeQty ? quote.shares - safeQty : null,
    belowOneShare: false,
  }
}

// Exact points text from integer mu, trimming trailing fractional digits:
// 185000 -> "185", 85100 -> "85.1", 1 -> "0.001".
export function formatMuAsPoints(mu: number): string {
  if (!Number.isSafeInteger(mu) || mu < 0) {
    throw new Error('mu must be a non-negative safe integer')
  }
  const whole = Math.floor(mu / MU_PER_POINT)
  const remainder = mu % MU_PER_POINT
  if (remainder === 0) return formatInt(whole)
  const fraction = String(remainder).padStart(3, '0').replace(/0+$/, '')
  return `${formatInt(whole)}.${fraction}`
}
