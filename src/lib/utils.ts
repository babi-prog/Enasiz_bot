import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { WebApp } from './telegram'
import type { Quote } from '../types/market'

export const MU_PER_POINT = 1000
export const PAYOUT_PER_SHARE_MU = 1000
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
export function quoteForecast(stake_mu: number, price_mu: number): Quote | null {
  if (!Number.isSafeInteger(stake_mu) || stake_mu <= 0 || !isValidPriceMu(price_mu)) return null
  const shares = (stake_mu - (stake_mu % price_mu)) / price_mu // exact floor
  if (shares < 1) return null
  const cost_mu = shares * price_mu
  const payout_mu = shares * PAYOUT_PER_SHARE_MU
  return {
    stake_mu, price_mu, shares, cost_mu,
    remainder_mu: stake_mu - cost_mu,
    payout_mu,
    profit_mu: payout_mu - cost_mu,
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
