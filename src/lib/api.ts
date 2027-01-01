import { WebApp } from './telegram'
import type {
  ApiAuthSession,
  ApiBook,
  ApiCancelResponse,
  ApiDashboard,
  ApiHistoryPage,
  ApiLedgerPage,
  ApiMarket,
  ApiMarketHistory,
  ApiPlaceOrderRequest,
  ApiPlaceOrderResponse,
  ApiPortfolio,
  ApiPosition,
  ApiSuggestion,
  ApiSuggestionApproveRequest,
  ApiSuggestionApproveResponse,
  ApiSuggestionCreateRequest,
  Category,
  HistoryRange,
} from '../types/market'

function normalizeApiBase(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, '')
  if (!trimmed) return '/api'
  return /\/api$/i.test(trimmed) ? trimmed : `${trimmed}/api`
}

// Same-origin relative /api by default. VITE_API_URL is a local-dev-only override
// (origin or full /api base); production should leave it unset so the frontend talks
// to the FastAPI process on the same origin.
export const API_BASE = normalizeApiBase(import.meta.env.VITE_API_URL ?? '')

// Mock data is opt-in only for local development. Never enabled silently.
export const MOCK_MODE_ENABLED = import.meta.env.VITE_MOCK_MODE === 'true'

export type DataMode = 'live' | 'mock' | 'outside-telegram'
export type ModeReason = 'live' | 'explicit-mock' | 'outside-telegram'

export interface ModeSelection {
  mode: DataMode
  reason: ModeReason
  initData: string
}

export function getTelegramInitData(): string {
  try {
    if (WebApp.platform === 'unknown') return ''
    return typeof WebApp.initData === 'string' ? WebApp.initData : ''
  } catch {
    return ''
  }
}

export function selectDataMode(): ModeSelection {
  if (MOCK_MODE_ENABLED) {
    return { mode: 'mock', reason: 'explicit-mock', initData: '' }
  }
  const initData = getTelegramInitData()
  if (!initData) {
    return { mode: 'outside-telegram', reason: 'outside-telegram', initData: '' }
  }
  return { mode: 'live', reason: 'live', initData }
}

export class ApiRequestError extends Error {
  readonly status: number
  readonly retryAfterSeconds: number | null

  constructor(status: number, detail: string, retryAfterSeconds: number | null = null) {
    super(detail)
    this.name = 'ApiRequestError'
    this.status = status
    this.retryAfterSeconds = retryAfterSeconds
  }
}

export function describeApiError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.status === 0) return 'unable to reach the server'
    return error.message
  }
  if (error instanceof Error) return error.message
  return 'request failed'
}

interface AuthState {
  token: string
  accountId: number
  expiresAtMs: number
  expiresInSeconds: number
}

const RENEW_MARGIN_MS = 120_000
const PRE_REQUEST_RENEW_MS = 30_000
const RENEW_RETRY_MS = 15_000

// JWT lives in module memory only. Never written to localStorage/sessionStorage.
let authState: AuthState | null = null
let renewalTimer: number | null = null
let currentInitData = ''
let authFailureHandler: (() => void) | null = null

function clearRenewalTimer(): void {
  if (renewalTimer !== null) {
    window.clearTimeout(renewalTimer)
    renewalTimer = null
  }
}

function scheduleRenewal(): void {
  clearRenewalTimer()
  if (!authState) return
  const margin = Math.min(RENEW_MARGIN_MS, Math.floor(authState.expiresInSeconds * 1000 / 3))
  const delay = Math.max(1_000, authState.expiresAtMs - Date.now() - margin)
  renewalTimer = window.setTimeout(() => {
    void renewSession().catch(() => {
      if (!authState) return
      renewalTimer = window.setTimeout(() => {
        void renewSession().catch(() => {
          authFailureHandler?.()
        })
      }, RENEW_RETRY_MS)
    })
  }, delay)
}

function storeAuth(session: ApiAuthSession): AuthState {
  if (
    typeof session.token !== 'string' ||
    !Number.isSafeInteger(session.account_id) ||
    !Number.isSafeInteger(session.expires_in) ||
    session.expires_in <= 0
  ) {
    throw new ApiRequestError(0, 'Invalid auth response')
  }
  authState = {
    token: session.token,
    accountId: session.account_id,
    expiresAtMs: Date.now() + session.expires_in * 1000,
    expiresInSeconds: session.expires_in,
  }
  scheduleRenewal()
  return authState
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    return null
  }
}

function extractDetail(body: unknown): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item) {
            return String((item as { msg: unknown }).msg)
          }
          return JSON.stringify(item)
        })
        .join('; ')
    }
    return JSON.stringify(detail)
  }
  return ''
}

function parseRetryAfter(header: string | null): number | null {
  if (!header) return null
  const seconds = Number(header)
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : null
}

async function authRequest(path: string, init: RequestInit): Promise<ApiAuthSession> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'omit',
      headers: {
        'Content-Type': 'application/json',
        ...(init.headers ?? {}),
      },
    })
  } catch {
    throw new ApiRequestError(0, 'unable to reach the server')
  }
  const body = await readJson(response)
  if (!response.ok) {
    const detail = extractDetail(body) || `HTTP ${response.status}`
    throw new ApiRequestError(
      response.status,
      detail,
      parseRetryAfter(response.headers.get('Retry-After')),
    )
  }
  return body as ApiAuthSession
}

export function hasAuthSession(): boolean {
  return authState !== null
}

export function getAccountId(): number | null {
  return authState?.accountId ?? null
}

export function setAuthFailureHandler(handler: (() => void) | null): void {
  authFailureHandler = handler
}

export async function startSession(initData: string): Promise<AuthState> {
  currentInitData = initData
  const session = await authRequest('/auth/telegram', {
    method: 'POST',
    body: JSON.stringify({ init_data: initData }),
  })
  return storeAuth(session)
}

export async function renewSession(): Promise<AuthState> {
  if (!authState) {
    if (!currentInitData) throw new ApiRequestError(401, 'not authenticated')
    return startSession(currentInitData)
  }
  try {
    const session = await authRequest('/auth/renew', {
      method: 'POST',
      headers: { Authorization: `Bearer ${authState.token}` },
    })
    return storeAuth(session)
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 401 && currentInitData) {
      return startSession(currentInitData)
    }
    throw error
  }
}

export function stopSession(): void {
  clearRenewalTimer()
  authState = null
  currentInitData = ''
}

async function ensureFreshAuth(): Promise<void> {
  if (!authState) {
    if (!currentInitData) throw new ApiRequestError(401, 'not authenticated')
    await startSession(currentInitData)
    return
  }
  if (authState.expiresAtMs - Date.now() <= PRE_REQUEST_RENEW_MS) {
    await renewSession()
  }
}

async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  authenticated = true,
  retriedAuth = false,
): Promise<T> {
  if (authenticated) await ensureFreshAuth()
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  if (authenticated && authState) headers.set('Authorization', `Bearer ${authState.token}`)

  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'omit',
      headers,
    })
  } catch {
    throw new ApiRequestError(0, 'unable to reach the server')
  }

  if (response.status === 401 && authenticated && !retriedAuth && currentInitData) {
    await renewSession().catch(() => startSession(currentInitData))
    return apiFetch<T>(path, init, authenticated, true)
  }

  const body = await readJson(response)
  if (!response.ok) {
    const detail = extractDetail(body) || `HTTP ${response.status}`
    throw new ApiRequestError(
      response.status,
      detail,
      parseRetryAfter(response.headers.get('Retry-After')),
    )
  }
  return body as T
}

export function fetchMarkets(): Promise<ApiMarket[]> {
  return apiFetch<ApiMarket[]>('/markets', { method: 'GET' }, false)
}

export function fetchMarketBook(marketId: number): Promise<ApiBook> {
  return apiFetch<ApiBook>(`/markets/${marketId}/book`, { method: 'GET' }, false)
}

export function fetchMarketHistory(
  marketId: number,
  range: HistoryRange,
): Promise<ApiMarketHistory> {
  return apiFetch<ApiMarketHistory>(
    `/markets/${marketId}/history?range=${range}`,
    { method: 'GET' },
    false,
  )
}

export function fetchPortfolio(): Promise<ApiPortfolio> {
  return apiFetch<ApiPortfolio>('/me/portfolio', { method: 'GET' })
}

export function fetchBalance(): Promise<{ account_id: number; balance_mu: number }> {
  return apiFetch<{ account_id: number; balance_mu: number }>('/me/balance', { method: 'GET' })
}

export function fetchPositions(): Promise<{ account_id: number; positions: ApiPosition[] }> {
  return apiFetch<{ account_id: number; positions: ApiPosition[] }>('/me/positions', {
    method: 'GET',
  })
}

function pageQuery(cursor?: string | null, limit?: number): string {
  const params = new URLSearchParams()
  if (cursor) params.set('cursor', cursor)
  if (limit !== undefined) params.set('limit', String(limit))
  const query = params.toString()
  return query ? `?${query}` : ''
}

export function fetchDashboard(): Promise<ApiDashboard> {
  return apiFetch<ApiDashboard>('/me/dashboard', { method: 'GET' })
}

export function fetchHistory(
  cursor: string | null = null,
  limit?: number,
): Promise<ApiHistoryPage> {
  return apiFetch<ApiHistoryPage>(`/me/history${pageQuery(cursor, limit)}`, {
    method: 'GET',
  })
}

export function fetchLedger(
  cursor: string | null = null,
  limit?: number,
): Promise<ApiLedgerPage> {
  return apiFetch<ApiLedgerPage>(`/me/ledger${pageQuery(cursor, limit)}`, {
    method: 'GET',
  })
}

let clientOrderSequence = 0

export function createClientOrderId(accountId: number): string {
  clientOrderSequence += 1
  const randomPart =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${clientOrderSequence}`
  return `web-${accountId}-${randomPart}`.slice(0, 128)
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms)
  })
}

export function placeOrder(
  marketId: number,
  payload: ApiPlaceOrderRequest,
): Promise<ApiPlaceOrderResponse> {
  return apiFetch<ApiPlaceOrderResponse>(`/markets/${marketId}/orders`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

const ORDER_MAX_RETRIES = 3

export async function placeOrderWithRetry(
  marketId: number,
  payload: ApiPlaceOrderRequest,
): Promise<ApiPlaceOrderResponse> {
  let attempt = 0
  // Same payload (including client_order_id) is reused for every retry of this intent.
  while (true) {
    try {
      return await placeOrder(marketId, payload)
    } catch (error) {
      if (!(error instanceof ApiRequestError)) throw error
      const retryable =
        error.status === 503 || error.status === 0 || error.retryAfterSeconds !== null
      if (!retryable || attempt >= ORDER_MAX_RETRIES) throw error
      const retryAfterMs =
        error.retryAfterSeconds !== null ? error.retryAfterSeconds * 1000 : null
      const backoffMs = Math.min(250 * 2 ** attempt, 2_000)
      await sleep(retryAfterMs !== null ? Math.min(retryAfterMs, 5_000) : backoffMs)
      attempt += 1
    }
  }
}

export function cancelOrder(
  marketId: number,
  orderId: number,
  accountId: number,
): Promise<ApiCancelResponse> {
  return apiFetch<ApiCancelResponse>(`/markets/${marketId}/orders/${orderId}/cancel`, {
    method: 'POST',
    body: JSON.stringify({ account_id: accountId }),
  })
}

export type AdminResolution = 'YES' | 'NO' | 'VOID'

export interface ApiAdminCreateMarketRequest {
  question: string
  resolution_source: string
  fallback_source: string
  resolve_at: string | null
  category?: Category | null
}

// Admin key is supplied per call from in-memory component state only.
// It is never persisted, logged, or included in error messages.
async function adminFetch<T>(
  path: string,
  adminKey: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  headers.set('X-Admin-Key', adminKey)

  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'omit',
      headers,
    })
  } catch {
    throw new ApiRequestError(0, 'unable to reach the server')
  }

  const body = await readJson(response)
  if (!response.ok) {
    throw new ApiRequestError(
      response.status,
      extractDetail(body) || `HTTP ${response.status}`,
      parseRetryAfter(response.headers.get('Retry-After')),
    )
  }
  return body as T
}

// Checks the key against the existing admin create endpoint using an
// intentionally empty draft: a valid key reaches validation (422) and creates
// nothing, while a wrong key is rejected (401/403). No extra backend route.
export async function verifyAdminKey(adminKey: string): Promise<void> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}/admin/markets`, {
      method: 'POST',
      credentials: 'omit',
      headers: {
        'Content-Type': 'application/json',
        'X-Admin-Key': adminKey,
      },
      body: JSON.stringify({
        question: '',
        resolution_source: '',
        fallback_source: '',
        resolve_at: null,
      }),
    })
  } catch {
    throw new ApiRequestError(0, 'unable to reach the server')
  }
  if (response.status === 422) return
  const body = await readJson(response)
  if (!response.ok) {
    throw new ApiRequestError(response.status, extractDetail(body) || `HTTP ${response.status}`)
  }
}

export function adminCreateMarket(
  adminKey: string,
  payload: ApiAdminCreateMarketRequest,
): Promise<ApiMarket> {
  return adminFetch<ApiMarket>('/admin/markets', adminKey, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function adminResolveMarket(
  adminKey: string,
  marketId: number,
  resolution: AdminResolution,
): Promise<unknown> {
  return adminFetch<unknown>(`/admin/markets/${marketId}/resolve`, adminKey, {
    method: 'POST',
    body: JSON.stringify({ resolution }),
  })
}

export function createSuggestion(
  payload: ApiSuggestionCreateRequest,
): Promise<ApiSuggestion> {
  return apiFetch<ApiSuggestion>('/suggestions', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchAdminSuggestions(adminKey: string): Promise<ApiSuggestion[]> {
  return adminFetch<ApiSuggestion[]>('/admin/suggestions', adminKey, { method: 'GET' })
}

export function approveAdminSuggestion(
  adminKey: string,
  suggestionId: number,
  payload: ApiSuggestionApproveRequest,
): Promise<ApiSuggestionApproveResponse> {
  return adminFetch<ApiSuggestionApproveResponse>(
    `/admin/suggestions/${suggestionId}/approve`,
    adminKey,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export function rejectAdminSuggestion(
  adminKey: string,
  suggestionId: number,
): Promise<ApiSuggestion> {
  return adminFetch<ApiSuggestion>(
    `/admin/suggestions/${suggestionId}/reject`,
    adminKey,
    { method: 'POST' },
  )
}
