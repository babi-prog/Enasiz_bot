import type { Quote } from '../types/market'

export const MU_PER_POINT = 1000
export const RETURN_PER_SHARE_MU = 1000

export function isValidPriceMu(p: number): boolean {
  return Number.isInteger(p) && p >= 10 && p <= 990 && p % 10 === 0
}

export function complementPrice(yes: number): number {
  return 1000 - yes
}

export function priceToPercent(yesPriceMu: number): number | null {
  if (!isValidPriceMu(yesPriceMu)) return null
  return (yesPriceMu - (yesPriceMu % 10)) / 10
}

export function quoteForecast(budget_mu: number, price_mu: number): Quote | null {
  if (!Number.isSafeInteger(budget_mu) || budget_mu <= 0 || !isValidPriceMu(price_mu)) return null
  const shares = (budget_mu - (budget_mu % price_mu)) / price_mu // exact floor
  if (shares < 1) return null
  const cost_mu = shares * price_mu
  const return_mu = shares * RETURN_PER_SHARE_MU
  return {
    budget_mu, price_mu, shares, cost_mu,
    remainder_mu: budget_mu - cost_mu,
    return_mu,
    profit_mu: return_mu - cost_mu,
  }
}

export function formatInt(n: number): string {
  return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}
