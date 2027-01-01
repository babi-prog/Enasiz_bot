import type { DictKey } from '../locales/dictionary'
import type { HorizonBucket, Lang, Market } from '../types/market'

export type HorizonFilter = 'all' | HorizonBucket

export function marketHorizon(market: Market): HorizonBucket {
  return market.bucket ?? 'long'
}

export function parseResolveAt(value: string): Date | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  let iso = trimmed
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
    iso = `${iso}T00:00:00Z`
  } else if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(iso)) {
    iso = `${iso.replace(' ', 'T')}Z`
  } else if (!/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso)) {
    iso = `${iso}Z`
  }
  const parsed = Date.parse(iso)
  return Number.isNaN(parsed) ? null : new Date(parsed)
}

export function formatHorizonLabel(
  resolveAt: string,
  lang: Lang,
  t: Record<DictKey, string>,
  nowMs: number = Date.now(),
): string | null {
  const date = parseResolveAt(resolveAt)
  if (!date) return null
  const days = Math.max(0, Math.ceil((date.getTime() - nowMs) / 86_400_000))
  if (days <= 14) return t.resolvesInDays.replace('{days}', String(days))
  const monthYear = new Intl.DateTimeFormat(lang === 'am' ? 'am-ET' : 'en-US', {
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(date)
  return t.resolvesOnDate.replace('{date}', monthYear)
}
