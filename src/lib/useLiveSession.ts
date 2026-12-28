import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiRequestError,
  hasAuthSession,
  setAuthFailureHandler,
  startSession,
  stopSession,
} from './api'
import { loadLiveSnapshot, type LiveSnapshot } from './liveData'

const POLL_INTERVAL_MS = 8_000

export interface LiveSessionState {
  data: LiveSnapshot | null
  loading: boolean
  error: string | null
  stale: boolean
  refreshing: boolean
}

function errorText(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.status === 0 || error.message === 'network error') return 'network error'
    return error.message
  }
  if (error instanceof Error) return error.message
  return 'request failed'
}

export function useLiveSession(enabled: boolean, initData: string) {
  const [state, setState] = useState<LiveSessionState>({
    data: null,
    loading: enabled,
    error: null,
    stale: false,
    refreshing: false,
  })
  const generationRef = useRef(0)
  const inFlightRef = useRef(false)
  const dataRef = useRef<LiveSnapshot | null>(null)

  const refresh = useCallback(async (): Promise<void> => {
    if (!enabled || !initData) return
    if (inFlightRef.current) return
    const generation = generationRef.current
    inFlightRef.current = true
    setState((previous) => ({
      ...previous,
      loading: previous.data === null,
      refreshing: true,
    }))
    try {
      if (!hasAuthSession()) await startSession(initData)
      const snapshot = await loadLiveSnapshot()
      if (generation !== generationRef.current) return
      dataRef.current = snapshot
      setState({
        data: snapshot,
        loading: false,
        error: null,
        stale: false,
        refreshing: false,
      })
    } catch (error) {
      if (generation !== generationRef.current) return
      setState((previous) => ({
        data: previous.data,
        loading: false,
        error: errorText(error),
        stale: previous.data !== null,
        refreshing: false,
      }))
    } finally {
      inFlightRef.current = false
    }
  }, [enabled, initData])

  useEffect(() => {
    generationRef.current += 1
    const generation = generationRef.current
    inFlightRef.current = false
    dataRef.current = null

    if (!enabled || !initData) {
      setState({ data: null, loading: false, error: null, stale: false, refreshing: false })
      return
    }

    setState({ data: null, loading: true, error: null, stale: false, refreshing: true })
    void refresh()
    const poll = window.setInterval(() => {
      void refresh()
    }, POLL_INTERVAL_MS)

    setAuthFailureHandler(() => {
      if (generation !== generationRef.current) return
      setState((previous) => ({
        ...previous,
        loading: false,
        error: 'session renewal failed',
        stale: previous.data !== null,
      }))
    })

    return () => {
      generationRef.current += 1
      window.clearInterval(poll)
      setAuthFailureHandler(null)
      stopSession()
    }
  }, [enabled, initData, refresh])

  return { ...state, refresh }
}
