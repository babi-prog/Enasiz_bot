import { useEffect, useState } from 'react'
import type { DictKey } from '../locales/dictionary'
import type { Market } from '../types/market'
import { parseResolveAt } from './horizon'

export const CLOSING_SOON_WINDOW_MS = 48 * 60 * 60 * 1000

function resolveTimestamp(market: Market): number | null {
  const raw = market.resolve_at ?? market.resolves_on
  if (!raw) return null
  const parsed = parseResolveAt(raw)
  return parsed ? parsed.getTime() : null
}

function isOpenForClosing(market: Market): boolean {
  return !market.live || market.live.status === 'OPEN'
}

export function closingSoonRemainingMs(
  market: Market,
  nowMs: number = Date.now(),
): number | null {
  if (!isOpenForClosing(market)) return null
  const resolveMs = resolveTimestamp(market)
  if (resolveMs === null) return null
  const remaining = resolveMs - nowMs
  if (remaining <= 0 || remaining > CLOSING_SOON_WINDOW_MS) return null
  return remaining
}

export function isClosingSoon(market: Market, nowMs: number = Date.now()): boolean {
  return closingSoonRemainingMs(market, nowMs) !== null
}

export function formatClosingSoonCountdown(
  market: Market,
  nowMs: number,
  t: Record<DictKey, string>,
): string | null {
  const remaining = closingSoonRemainingMs(market, nowMs)
  if (remaining === null) return null
  const totalMinutes = Math.max(1, Math.ceil(remaining / 60_000))
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  const time =
    hours > 0
      ? t.closingHoursMinutes
          .replace('{h}', String(hours))
          .replace('{m}', String(minutes))
      : t.closingMinutes.replace('{m}', String(minutes))
  return t.closingIn.replace('{time}', time)
}

// Re-renders once per minute on the minute boundary so countdown labels and
// the 48-hour closing-soon window stay fresh without per-second updates.
export function useMinuteNow(): number {
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    let intervalId: number | null = null
    const delay = 60_000 - (Date.now() % 60_000)
    const timeoutId = window.setTimeout(() => {
      setNowMs(Date.now())
      intervalId = window.setInterval(() => {
        setNowMs(Date.now())
      }, 60_000)
    }, delay)
    return () => {
      window.clearTimeout(timeoutId)
      if (intervalId !== null) window.clearInterval(intervalId)
    }
  }, [])

  return nowMs
}
