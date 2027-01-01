import { useEffect, useState } from 'react'
import { fetchMarketHistory } from './api'
import type { HistoryPoint, HistoryRange } from '../types/market'

interface HistoryResult {
  key: string
  points: HistoryPoint[]
  error: boolean
}

export interface MarketHistoryState {
  points: HistoryPoint[]
  loading: boolean
  error: boolean
}

export function useMarketHistory(
  marketId: number | null,
  range: HistoryRange,
): MarketHistoryState {
  const requestKey = marketId === null ? null : `${marketId}:${range}`
  const [result, setResult] = useState<HistoryResult | null>(null)

  useEffect(() => {
    if (marketId === null || requestKey === null) return
    let cancelled = false
    fetchMarketHistory(marketId, range).then(
      (history) => {
        if (cancelled) return
        setResult({ key: requestKey, points: history.points, error: false })
      },
      () => {
        if (cancelled) return
        setResult({ key: requestKey, points: [], error: true })
      },
    )
    return () => {
      cancelled = true
    }
  }, [marketId, range, requestKey])

  if (requestKey === null) return { points: [], loading: false, error: false }
  if (result?.key !== requestKey) return { points: [], loading: true, error: false }
  return { points: result.points, loading: false, error: result.error }
}

export function useSparkHistories(idsKey: string): Record<number, HistoryPoint[]> {
  const [histories, setHistories] = useState<Record<number, HistoryPoint[]>>({})

  useEffect(() => {
    if (!idsKey) return
    let cancelled = false
    const ids = idsKey
      .split(',')
      .map((value) => Number(value))
      .filter((value) => Number.isSafeInteger(value))

    const load = () => {
      void Promise.allSettled(
        ids.map((id) =>
          fetchMarketHistory(id, '1d').then((history) => [id, history.points] as const),
        ),
      ).then((results) => {
        if (cancelled) return
        const next: Record<number, HistoryPoint[]> = {}
        for (const result of results) {
          if (result.status === 'fulfilled' && result.value[1].length > 0) {
            next[result.value[0]] = result.value[1]
          }
        }
        setHistories(next)
      })
    }

    load()
    const timer = window.setInterval(load, 30_000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [idsKey])

  return idsKey ? histories : {}
}
