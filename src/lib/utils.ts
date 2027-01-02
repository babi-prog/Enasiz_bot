import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { WebApp } from './telegram'
import { MU_PER_POINT, formatInt } from './quoteMath'

export {
  MU_PER_POINT,
  RETURN_PER_SHARE_MU,
  complementPrice,
  formatInt,
  isValidPriceMu,
  priceToPercent,
  quoteForecast,
} from './quoteMath'

export const WELCOME_GRANT_MU = 1_000_000

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs))
}
export interface MuSplit {
  balance_mu: number
  points: number
  remainder_mu: number
}
export function splitMu(mu: number): MuSplit {
  if (!Number.isSafeInteger(mu)) throw new Error('mu must be a safe integer')
  const remainder = mu % MU_PER_POINT
  const points = (mu - remainder) / MU_PER_POINT
  if (!Number.isSafeInteger(points)) throw new Error('points must be a safe integer')
  return { balance_mu: mu, points, remainder_mu: remainder }
}
// Exact balance text: whole points plus the integer mu remainder, never a decimal.
export function formatExactMu(mu: number, pointsLabel: string): string {
  const { points, remainder_mu } = splitMu(mu)
  return `${formatInt(points)} ${pointsLabel} + ${formatInt(remainder_mu)} mu`
}
// Format integer basis points (1/100 of a percent) as an exact percent string
// using integer arithmetic only.
export function formatBpsPercent(bps: number): string {
  if (!Number.isSafeInteger(bps) || bps < 0) {
    throw new Error('bps must be a non-negative safe integer')
  }
  const whole = (bps - (bps % 100)) / 100
  const fraction = bps % 100
  if (fraction === 0) return `${whole}%`
  return `${whole}.${String(fraction).padStart(2, '0')}%`
}
export function bpsWholePercent(bps: number): number {
  if (!Number.isSafeInteger(bps) || bps < 0) {
    throw new Error('bps must be a non-negative safe integer')
  }
  return (bps - (bps % 100)) / 100
}
export function formatMuDelta(delta: number): string {
  if (!Number.isSafeInteger(delta)) throw new Error('delta must be a safe integer')
  return `${delta > 0 ? '+' : ''}${formatInt(delta)} mu`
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
