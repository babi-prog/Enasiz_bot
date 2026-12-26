export type Lang = 'en' | 'am'
export type Category = 'tech' | 'sports' | 'weather' | 'culture' | 'exams'
export type Side = 'yes' | 'no'
export type Localized = Record<Lang, string>
export interface BookLevel { price_mu: number; shares: number }
export interface Market {
  id: string; category: Category; question: Localized; source: string
  resolves_on: string; volume_points: number; yes_price_mu: number
  featured: boolean; mm_quoting: boolean
  book: { bids: BookLevel[]; asks: BookLevel[] }
}
export interface Quote {
  stake_mu: number; price_mu: number; shares: number; cost_mu: number
  remainder_mu: number; payout_mu: number; profit_mu: number
}
export interface Position extends Quote {
  id: string; market_id: string; side: Side; created_at: number
}
