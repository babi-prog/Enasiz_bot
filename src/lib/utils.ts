import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { WebApp } from './telegram'
import type { Quote } from '../types/market'

export const MU_PER_POINT = 1000
export const RETURN_PER_SHARE_MU = 1000
export const WELCOME_GRANT_MU = 1_000_000

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs))
}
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
export function formatPoints(mu: number): string {
  const rem = mu % MU_PER_POINT
  const whole = formatInt((mu - rem) / MU_PER_POINT)
  return rem === 0 ? whole : `${whole}.${String(rem).padStart(3, '0')}`
}
export function haptic(kind: 'select' | 'success' | 'error'): void {
  try {
    if (WebApp.platform === 'unknown' || !WebApp.isVersionAtLeast('6.1')) return
    if (kind === 'select') {
      WebApp.HapticFeedback.selectionChanged()
    } else {
      WebApp.HapticFeedback.notificationOccurred(kind)
    }
  } catch {
    // Telegram APIs are unavailable in a normal browser.
  }
}
