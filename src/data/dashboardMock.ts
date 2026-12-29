import type {
  ApiCalibrationBucket,
  ApiDashboard,
  ApiHistoryItem,
  ApiHistoryPage,
  ApiLedgerItem,
  ApiLedgerPage,
} from '../types/market'

// Unique marker used to verify that a normal production build excludes these fixtures.
export const MOCK_DASHBOARD_MARKER = 'ENASIZ_MOCK_DASHBOARD_FIXTURE_2026'

const PAGE_SIZE = 2
const MOCK_CURSOR_PREFIX = 'mock:'

const mockOpenPositionQuestion = `${MOCK_DASHBOARD_MARKER} — Will Addis Ababa get rain in the first week of April 2027?`
const mockSecondQuestion = 'Will an Ethiopian athlete win a 2027 Boston Marathon title?'

const calibration: ApiCalibrationBucket[] = [
  { bucket: 0, lower_bps: 0, upper_bps: 1000, count: 0, correct: 0, avg_entry_bps: null, observed_bps: null },
  { bucket: 1, lower_bps: 1000, upper_bps: 2000, count: 0, correct: 0, avg_entry_bps: null, observed_bps: null },
  { bucket: 2, lower_bps: 2000, upper_bps: 3000, count: 0, correct: 0, avg_entry_bps: null, observed_bps: null },
  { bucket: 3, lower_bps: 3000, upper_bps: 4000, count: 1, correct: 1, avg_entry_bps: 3000, observed_bps: 10000 },
  { bucket: 4, lower_bps: 4000, upper_bps: 5000, count: 1, correct: 1, avg_entry_bps: 4000, observed_bps: 10000 },
  { bucket: 5, lower_bps: 5000, upper_bps: 6000, count: 1, correct: 1, avg_entry_bps: 5500, observed_bps: 10000 },
  { bucket: 6, lower_bps: 6000, upper_bps: 7000, count: 1, correct: 0, avg_entry_bps: 6200, observed_bps: 0 },
  { bucket: 7, lower_bps: 7000, upper_bps: 8000, count: 0, correct: 0, avg_entry_bps: null, observed_bps: null },
  { bucket: 8, lower_bps: 8000, upper_bps: 9000, count: 0, correct: 0, avg_entry_bps: null, observed_bps: null },
  { bucket: 9, lower_bps: 9000, upper_bps: 10000, count: 0, correct: 0, avg_entry_bps: null, observed_bps: null },
]

const dashboard: ApiDashboard = {
  account_id: 1,
  balance: { balance_mu: 998_360, points: 998, remainder_mu: 360 },
  reserved_mu: 1_640,
  positions: [
    {
      market_id: 102,
      question: mockOpenPositionQuestion,
      yes_qty: 12,
      no_qty: 0,
      reserved_yes: 0,
      reserved_no: 0,
      yes_price_mu: 620,
      yes_estimated_value_mu: 7_440,
      no_estimated_value_mu: 0,
      estimated_value_mu: 7_440,
    },
    {
      market_id: 104,
      question: mockSecondQuestion,
      yes_qty: 0,
      no_qty: 5,
      reserved_yes: 0,
      reserved_no: 0,
      yes_price_mu: null,
      yes_estimated_value_mu: 0,
      no_estimated_value_mu: null,
      estimated_value_mu: null,
    },
  ],
  open_orders: [
    {
      id: 5,
      market_id: 102,
      question: mockOpenPositionQuestion,
      side: 'yes',
      action: 'buy',
      price_mu: 410,
      qty: 10,
      remaining: 4,
      reserved_mu: 1_640,
      status: 'open',
      created_at: '2026-12-29 17:00:00',
    },
  ],
  stats: {
    resolved: 4,
    correct: 3,
    accuracy_bps: 7500,
    streak: 1,
    best_streak: 2,
    calibration,
  },
  latest_result: {
    market_id: 105,
    question: 'Will the 2027 Timkat festival draw a record crowd?',
    side: 'yes',
    result: 'yes',
    correct: true,
    entry_price_mu: 550,
    resolved_at: '2026-12-29 16:30:00',
  },
  suggested_market: {
    id: 3,
    question: 'Will the 2027 Grade 12 national exam pass rate exceed 10%?',
    resolution_source: 'Education Ministry (mock)',
    fallback_source: 'Mock fallback',
    status: 'open',
    created_at: '2026-12-29 12:00:00',
  },
}

const history: ApiHistoryItem[] = [
  {
    kind: 'result',
    id: 105,
    created_at: '2026-12-29 16:30:00',
    market_id: 105,
    question: 'Will the 2027 Timkat festival draw a record crowd?',
    side: 'yes',
    result: 'yes',
    correct: true,
    entry_price_mu: 550,
    resolved_at: '2026-12-29 16:30:00',
  },
  {
    kind: 'fill',
    id: 12,
    created_at: '2026-12-29 15:10:00',
    market_id: 102,
    question: mockOpenPositionQuestion,
    side: 'yes',
    action: 'buy',
    qty: 12,
    price_mu: 620,
    amount_mu: 7_440,
  },
  {
    kind: 'result',
    id: 104,
    created_at: '2026-12-29 14:00:00',
    market_id: 104,
    question: mockSecondQuestion,
    side: 'yes',
    result: 'no',
    correct: false,
    entry_price_mu: 620,
    resolved_at: '2026-12-29 14:00:00',
  },
  {
    kind: 'fill',
    id: 11,
    created_at: '2026-12-29 13:20:00',
    market_id: 104,
    question: mockSecondQuestion,
    side: 'yes',
    action: 'sell',
    qty: 2,
    price_mu: 600,
    amount_mu: 1_200,
  },
  {
    kind: 'result',
    id: 101,
    created_at: '2026-12-29 13:00:00',
    market_id: 101,
    question: 'Will the 2027 Ethiopian coffee harvest exceed last year?',
    side: 'no',
    result: 'no',
    correct: true,
    entry_price_mu: 300,
    resolved_at: '2026-12-29 13:00:00',
  },
  {
    kind: 'result',
    id: 100,
    created_at: '2026-12-29 12:00:00',
    market_id: 100,
    question: 'Will Addis Ababa open a new rail line in 2027?',
    side: 'yes',
    result: 'yes',
    correct: true,
    entry_price_mu: 400,
    resolved_at: '2026-12-29 12:00:00',
  },
]

const ledger: ApiLedgerItem[] = [
  {
    id: 1,
    delta_mu: 1_000_000,
    kind: 'welcome_grant',
    created_at: '2026-12-29 12:00:00',
    balance_after_mu: 1_000_000,
  },
  {
    id: 2,
    delta_mu: -2_500,
    kind: 'order_reserved',
    created_at: '2026-12-29 12:05:00',
    balance_after_mu: 997_500,
  },
  {
    id: 3,
    delta_mu: 2_500,
    kind: 'order_released',
    created_at: '2026-12-29 12:10:00',
    balance_after_mu: 1_000_000,
  },
  {
    id: 4,
    delta_mu: -1_640,
    kind: 'order_reserved',
    created_at: '2026-12-29 17:00:00',
    balance_after_mu: 998_360,
  },
]

function parseOffset(cursor: string | null): number {
  if (!cursor || !cursor.startsWith(MOCK_CURSOR_PREFIX)) return 0
  const raw = cursor.slice(MOCK_CURSOR_PREFIX.length)
  if (!/^\d+$/.test(raw)) return 0
  const offset = Number(raw)
  return Number.isSafeInteger(offset) && offset >= 0 ? offset : 0
}

function cursorFor(offset: number, total: number): string | null {
  return offset < total ? `${MOCK_CURSOR_PREFIX}${offset}` : null
}

export async function loadMockDashboard(): Promise<ApiDashboard> {
  return dashboard
}

export async function loadMockHistory(cursor: string | null): Promise<ApiHistoryPage> {
  const offset = parseOffset(cursor)
  const items = history.slice(offset, offset + PAGE_SIZE)
  return { items, next_cursor: cursorFor(offset + items.length, history.length) }
}

export async function loadMockLedger(cursor: string | null): Promise<ApiLedgerPage> {
  const offset = parseOffset(cursor)
  const items = ledger.slice(offset, offset + PAGE_SIZE)
  return { items, next_cursor: cursorFor(offset + items.length, ledger.length) }
}
