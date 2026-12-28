import { useCallback, useEffect, useRef, useState } from 'react'
import {
  describeApiError,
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
  const queuedRefreshRef = useRef(false)

  const refresh = useCallback(async (): Promise<void> => {
    if (!enabled || !initData) return
    if (inFlightRef.current) {
      // A poll or an earlier refresh is running. Queue one follow-up so an order
      // fill that lands mid-request is reflected as soon as the request finishes.
      queuedRefreshRef.current = true
      return
    }
    const generation = generationRef.current
    inFlightRef.current = true
    try {
      let runAgain = true
      while (runAgain) {
        runAgain = false
        queuedRefreshRef.current = false
        setState((previous) => ({
          ...previous,
          loading: previous.data === null,
          refreshing: true,
        }))
        try {
          if (!hasAuthSession()) await startSession(initData)
          const snapshot = await loadLiveSnapshot()
          if (generation !== generationRef.current) return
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
            error: describeApiError(error),
            stale: previous.data !== null,
            refreshing: false,
          }))
        }
        if (queuedRefreshRef.current && generation === generationRef.current) {
          runAgain = true
        }
      }
    } finally {
      if (generation === generationRef.current) inFlightRef.current = false
    }
  }, [enabled, initData])

  useEffect(() => {
    generationRef.current += 1
    const generation = generationRef.current
    inFlightRef.current = false
    queuedRefreshRef.current = false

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
