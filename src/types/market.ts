export type Lang = 'en' | 'am'
export type Category = 'tech' | 'sports' | 'weather' | 'culture' | 'exams'
export type Side = 'yes' | 'no'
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
  resolves_on?: string; volume_points?: number; yes_price_mu: number | null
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
