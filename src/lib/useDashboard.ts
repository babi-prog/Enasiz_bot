import { useCallback, useEffect, useRef, useState } from 'react'
import {
  describeApiError,
  fetchDashboard,
  fetchHistory,
  fetchLedger,
  getAccountId,
} from './api'
import type {
  ApiDashboard,
  ApiHistoryItem,
  ApiHistoryPage,
  ApiLedgerItem,
  ApiLedgerPage,
} from '../types/market'

export type DashboardMode = 'live' | 'mock'

export interface DashboardData {
  dashboard: ApiDashboard
  history: ApiHistoryItem[]
  historyNextCursor: string | null
  ledger: ApiLedgerItem[]
  ledgerNextCursor: string | null
}

export interface DashboardState {
  data: DashboardData | null
  loading: boolean
  refreshing: boolean
  error: string | null
  loadingMoreHistory: boolean
  loadingMoreLedger: boolean
  historyLoadError: string | null
  ledgerLoadError: string | null
}

async function loadMockModule() {
  if (import.meta.env.VITE_MOCK_MODE === 'true') {
    return await import('../data/dashboardMock')
  }
  throw new Error('mock mode is disabled')
}

async function loadLiveSnapshot(): Promise<DashboardData> {
  const [dashboard, history, ledger] = await Promise.all([
    fetchDashboard(),
    fetchHistory(),
    fetchLedger(),
  ])
  const accountId = getAccountId()
  if (accountId === null || dashboard.account_id !== accountId) {
    throw new Error('account mismatch')
  }
  return {
    dashboard,
    history: history.items,
    historyNextCursor: history.next_cursor,
    ledger: ledger.items,
    ledgerNextCursor: ledger.next_cursor,
  }
}

async function loadMockSnapshot(): Promise<DashboardData> {
  const mock = await loadMockModule()
  const [dashboard, history, ledger] = await Promise.all([
    mock.loadMockDashboard(),
    mock.loadMockHistory(null),
    mock.loadMockLedger(null),
  ])
  return {
    dashboard,
    history: history.items,
    historyNextCursor: history.next_cursor,
    ledger: ledger.items,
    ledgerNextCursor: ledger.next_cursor,
  }
}

async function loadMockHistoryPage(cursor: string): Promise<ApiHistoryPage> {
  const mock = await loadMockModule()
  return mock.loadMockHistory(cursor)
}

async function loadMockLedgerPage(cursor: string): Promise<ApiLedgerPage> {
  const mock = await loadMockModule()
  return mock.loadMockLedger(cursor)
}

export function useDashboardData(mode: DashboardMode, enabled = true) {
  const [state, setState] = useState<DashboardState>({
    data: null,
    loading: true,
    refreshing: false,
    error: null,
    loadingMoreHistory: false,
    loadingMoreLedger: false,
    historyLoadError: null,
    ledgerLoadError: null,
  })
  const generationRef = useRef(0)

  useEffect(() => {
    generationRef.current += 1
    const generation = generationRef.current
    if (!enabled) {
      return () => {
        generationRef.current += 1
      }
    }
    void (async () => {
      try {
        const data = mode === 'mock' ? await loadMockSnapshot() : await loadLiveSnapshot()
        if (generation !== generationRef.current) return
        setState((previous) => ({
          ...previous,
          data,
          loading: false,
          refreshing: false,
          error: null,
        }))
      } catch (error) {
        if (generation !== generationRef.current) return
        setState((previous) => ({
          ...previous,
          loading: false,
          refreshing: false,
          error: describeApiError(error),
        }))
      }
    })()
    return () => {
      generationRef.current += 1
    }
  }, [mode, enabled])

  const refresh = useCallback(async (): Promise<void> => {
    if (!enabled) return
    generationRef.current += 1
    const generation = generationRef.current
    setState((previous) => ({
      ...previous,
      loading: previous.data === null,
      refreshing: true,
      error: null,
      loadingMoreHistory: false,
      loadingMoreLedger: false,
      historyLoadError: null,
      ledgerLoadError: null,
    }))
    try {
      const data = mode === 'mock' ? await loadMockSnapshot() : await loadLiveSnapshot()
      if (generation !== generationRef.current) return
      setState((previous) => ({
        ...previous,
        data,
        loading: false,
        refreshing: false,
        error: null,
      }))
    } catch (error) {
      if (generation !== generationRef.current) return
      setState((previous) => ({
        ...previous,
        loading: false,
        refreshing: false,
        error: describeApiError(error),
      }))
    }
  }, [mode, enabled])

  const historyCursor = state.data?.historyNextCursor ?? null
  const historyLoading = state.loadingMoreHistory
  const loadMoreHistory = useCallback(async (): Promise<void> => {
    if (!historyCursor || historyLoading) return
    const generation = generationRef.current
    setState((previous) => ({
      ...previous,
      loadingMoreHistory: true,
      historyLoadError: null,
    }))
    try {
      const page =
        mode === 'mock'
          ? await loadMockHistoryPage(historyCursor)
          : await fetchHistory(historyCursor)
      if (generation !== generationRef.current) return
      setState((previous) => {
        if (!previous.data) return previous
        const seen = new Set(
          previous.data.history.map((item) => `${item.kind}:${item.id}`),
        )
        const appended = page.items.filter(
          (item) => !seen.has(`${item.kind}:${item.id}`),
        )
        return {
          ...previous,
          data: {
            ...previous.data,
            history: [...previous.data.history, ...appended],
            historyNextCursor: page.next_cursor,
          },
          loadingMoreHistory: false,
          historyLoadError: null,
        }
      })
    } catch (error) {
      if (generation !== generationRef.current) return
      setState((previous) => ({
        ...previous,
        loadingMoreHistory: false,
        historyLoadError: describeApiError(error),
      }))
    }
  }, [historyCursor, historyLoading, mode])

  const ledgerCursor = state.data?.ledgerNextCursor ?? null
  const ledgerLoading = state.loadingMoreLedger
  const loadMoreLedger = useCallback(async (): Promise<void> => {
    if (!ledgerCursor || ledgerLoading) return
    const generation = generationRef.current
    setState((previous) => ({
      ...previous,
      loadingMoreLedger: true,
      ledgerLoadError: null,
    }))
    try {
      const page =
        mode === 'mock'
          ? await loadMockLedgerPage(ledgerCursor)
          : await fetchLedger(ledgerCursor)
      if (generation !== generationRef.current) return
      setState((previous) => {
        if (!previous.data) return previous
        const seen = new Set(previous.data.ledger.map((item) => item.id))
        const appended = page.items.filter((item) => !seen.has(item.id))
        return {
          ...previous,
          data: {
            ...previous.data,
            ledger: [...previous.data.ledger, ...appended],
            ledgerNextCursor: page.next_cursor,
          },
          loadingMoreLedger: false,
          ledgerLoadError: null,
        }
      })
    } catch (error) {
      if (generation !== generationRef.current) return
      setState((previous) => ({
        ...previous,
        loadingMoreLedger: false,
        ledgerLoadError: describeApiError(error),
      }))
    }
  }, [ledgerCursor, ledgerLoading, mode])

  return {
    data: state.data,
    loading: state.loading,
    refreshing: state.refreshing,
    error: state.error,
    loadingMoreHistory: state.loadingMoreHistory,
    loadingMoreLedger: state.loadingMoreLedger,
    historyLoadError: state.historyLoadError,
    ledgerLoadError: state.ledgerLoadError,
    refresh,
    loadMoreHistory,
    loadMoreLedger,
  }
}
