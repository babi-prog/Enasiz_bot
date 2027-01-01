export type Lang = 'en' | 'am'
export type Category = 'tech' | 'sports' | 'weather' | 'culture' | 'exams' | 'community'
export type Side = 'yes' | 'no'
export type HorizonBucket = 'short' | 'long'
export type HistoryRange = '1d' | '1w' | 'all'
export interface HistoryPoint { timestamp: string; yes_percent: number }
export type Localized = Record<Lang, string>
export interface BookLevel { price_mu: number; shares: number }
export interface LiveMarketMeta {
  numeric_id: number
  status: 'OPEN' | 'RESOLVED' | 'VOID'
  resolution: 'YES' | 'NO' | 'VOID' | null
  fallback_source: string
  collateral_mu: number
  created_at: string
  resolved_at: string | null
  last_trade_yes_price_mu: number | null
  best_bid_mu: number | null
  best_ask_mu: number | null
  buy_yes_price_mu: number | null
  buy_no_price_mu: number | null
  fetched_at_ms: number
}
export interface Market {
  id: string; category?: Category; question: Localized; source: string
  resolves_on?: string; resolve_at?: string | null; bucket?: HorizonBucket
  volume_points?: number; yes_price_mu: number | null
  featured?: boolean; mm_quoting?: boolean
  book: { bids: BookLevel[]; asks: BookLevel[] }
  live?: LiveMarketMeta
}
export interface Quote {
  budget_mu: number; price_mu: number; shares: number; cost_mu: number
  remainder_mu: number; return_mu: number; profit_mu: number
}
export interface Position extends Quote {
  id: string; market_id: string; side: Side; created_at: number
}

export interface ApiMarket {
  id: number
  question: string
  resolution_source: string
  fallback_source: string
  status: 'OPEN' | 'RESOLVED' | 'VOID'
  resolution: 'YES' | 'NO' | 'VOID' | null
  collateral_mu: number
  created_at: string
  resolved_at: string | null
  resolve_at: string | null
  bucket: HorizonBucket
  category: Category | null
}
export interface ApiBookOrder {
  order_id: number
  account_id: number
  is_bot: boolean
  outcome: 'YES' | 'NO'
  action: 'BUY' | 'SELL'
  price_mu: number
  yes_price_mu: number
  remaining: number
  seq: number
}
export interface ApiBookLevel {
  price_mu: number
  qty: number
  orders: ApiBookOrder[]
}
export interface ApiBook {
  market_id: number
  status: 'OPEN' | 'RESOLVED' | 'VOID'
  resolution: 'YES' | 'NO' | 'VOID' | null
  collateral_mu: number
  last_trade_yes_price_mu: number | null
  bids: ApiBookLevel[]
  asks: ApiBookLevel[]
}
export interface ApiMarketHistory {
  market_id: number
  range: HistoryRange
  points: HistoryPoint[]
}
export interface ApiPosition {
  market_id: number
  yes_qty: number
  no_qty: number
  reserved_yes: number
  reserved_no: number
}
export interface ApiOrder {
  id: number
  account_id: number
  market_id: number
  client_order_id: string
  outcome: 'YES' | 'NO'
  action: 'BUY' | 'SELL'
  price_mu: number
  qty: number
  remaining: number
  reserved_mu: number
  status: 'OPEN' | 'FILLED' | 'CANCELLED'
  seq: number
}
export interface ApiPortfolio {
  account_id: number
  telegram_id: number
  balance_mu: number
  is_bot: boolean
  positions: ApiPosition[]
  orders: ApiOrder[]
}
export interface ApiAuthSession {
  token: string
  token_type: string
  expires_in: number
  account_id: number
}
export interface ApiPlaceOrderRequest {
  account_id: number
  client_order_id: string
  outcome: 'YES' | 'NO'
  action: 'BUY' | 'SELL'
  price_mu: number
  qty: number
}
export interface ApiFill {
  trade_id: number
  maker_order_id: number
  taker_order_id: number
  maker_account_id: number
  taker_account_id: number
  qty: number
  yes_price_mu: number
  type: 'MINT' | 'MERGE' | 'TRANSFER'
  price_improvement_mu: number
}
export interface ApiPlaceOrderResponse {
  order: ApiOrder
  fills: ApiFill[]
  cancelled_self_order_ids: number[]
}
export interface ApiCancelResponse {
  order: ApiOrder
  cancelled: boolean
}

export interface ApiBalance {
  balance_mu: number
  points: number
  remainder_mu: number
}

export interface ApiCalibrationBucket {
  bucket: number
  lower_bps: number
  upper_bps: number
  count: number
  correct: number
  avg_entry_bps: number | null
  observed_bps: number | null
}

export interface ApiDashboardStats {
  resolved: number
  correct: number
  accuracy_bps: number | null
  streak: number
  best_streak: number
  calibration: ApiCalibrationBucket[]
}

export interface ApiDashboardPosition {
  market_id: number
  question: string
  yes_qty: number
  no_qty: number
  reserved_yes: number
  reserved_no: number
  yes_price_mu: number | null
  yes_estimated_value_mu: number | null
  no_estimated_value_mu: number | null
  estimated_value_mu: number | null
}

export interface ApiDashboardOrder {
  id: number
  market_id: number
  question: string
  side: Side
  action: 'buy' | 'sell'
  price_mu: number
  qty: number
  remaining: number
  reserved_mu: number
  status: 'open'
  created_at: string
}

export interface ApiForecastResult {
  market_id: number
  question: string
  side: Side
  result: 'yes' | 'no' | 'void'
  correct: boolean | null
  entry_price_mu: number
  resolved_at: string
}

export interface ApiSuggestedMarket {
  id: number
  question: string
  resolution_source: string
  fallback_source: string
  status: 'open'
  created_at: string
}

export interface ApiDashboard {
  account_id: number
  balance: ApiBalance
  reserved_mu: number
  positions: ApiDashboardPosition[]
  open_orders: ApiDashboardOrder[]
  stats: ApiDashboardStats
  latest_result: ApiForecastResult | null
  suggested_market: ApiSuggestedMarket | null
}

export interface ApiHistoryFill {
  kind: 'fill'
  id: number
  created_at: string
  market_id: number
  question: string
  side: Side
  action: 'buy' | 'sell'
  qty: number
  price_mu: number
  amount_mu: number
}

export interface ApiHistoryResult {
  kind: 'result'
  id: number
  created_at: string
  market_id: number
  question: string
  side: Side
  result: 'yes' | 'no' | 'void'
  correct: boolean | null
  entry_price_mu: number
  resolved_at: string
}

export type ApiHistoryItem = ApiHistoryFill | ApiHistoryResult

export interface ApiHistoryPage {
  items: ApiHistoryItem[]
  next_cursor: string | null
}

export interface ApiLedgerItem {
  id: number
  delta_mu: number
  kind: string
  created_at: string
  balance_after_mu: number
}

export interface ApiLedgerPage {
  items: ApiLedgerItem[]
  next_cursor: string | null
}
export type SuggestionStatus = 'PENDING' | 'APPROVED' | 'REJECTED'
export interface ApiSuggestion {
  id: number
  account_id: number
  question: string
  resolution_source_hint: string | null
  resolve_at: string | null
  status: SuggestionStatus
  market_id: number | null
  created_at: string
  decided_at: string | null
}
export interface ApiSuggestionCreateRequest {
  question: string
  resolution_source_hint?: string | null
  resolve_at?: string | null
}
export interface ApiSuggestionApproveRequest {
  question?: string
  resolution_source?: string
  fallback_source?: string
  resolve_at?: string | null
  category?: Category | null
}
export interface ApiSuggestionApproveResponse {
  suggestion: ApiSuggestion
  market: ApiMarket
}
