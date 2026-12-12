export type Slot = {
  id: string
  holding: string | null
  budget: string
  qty: string
  cost: string
  realized: string
  buy_fee: string
  buy_fee_ngn?: string
  sell_target: string | null
  estimated: string | null
  average_buy: string | null
  market_profit?: string | null
  market_return?: string | null
  disposed_cost?: string
  retained_qty?: string
  retained_cost?: string
  retained_value?: string | null
  buying_allowance?: string
  realized_modeled?: boolean
}

type BuyCondition = 'unavailable' | 'waiting_dip' | 'waiting_rebound' | 'opportunity'

export type MarketObservation = {
  last?: string
  bid?: string | null
  ask?: string | null
  quote_source?: 'book' | 'ticker' | null
  quote_quality?: 'depth' | 'indicative' | 'unavailable'
  high?: string | null
  dip?: string | null
  rebound?: string | null
  freshness: 'unavailable' | 'fresh' | 'stale'
  condition: BuyCondition
  signal: BuyCondition | 'paused' | 'used'
  observed_at?: number
  evaluated_at: number | null
  next_at: number
}

export type OrderTime = {
  at: string
  source: 'exchange_fill' | 'exchange_fill_partial_times' | 'simulated_quote' | 'exchange_completed'
    | 'simulated_terminal' | 'reconciled' | 'submission_attempt' | 'exchange_created'
    | 'simulated_created' | 'scheduled_intent'
}

export type Order = {
  id: string; side: 'buy' | 'sell'; qty: string; status: string; limit: string
  exchange_id: string | null; remaining: string
  position: number | null; filled_qty: string; trade_value: string | null; average_price: string | null
  average_source: 'wallet' | 'fills'
  fees: {currency: string; amount: string; source: 'confirmed' | 'modeled' | 'simulated' | 'recorded'}[]
  realized_pnl: string | null; realized_modeled: boolean
  history_time: OrderTime | null; history_times: OrderTime[]
}

export type Profile = {
  id: string
  display_name: string
  email: string
  photo_url: string | null
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

type Account = {
  profile: Profile
  authenticated: true
  csrf: string
  reset_id: string
  consent: boolean
  buy: boolean
  sell: boolean
  available: string | null
  reserved: string
  btc: string | null
  live?: boolean
  connection?: 'connected' | 'disconnected' | 'error'
  connected?: boolean
  live_error?: string | null
  wallet_at?: number | null
  wallet_ngn?: string | null
  can_connect?: boolean
  execution_enabled?: boolean
  market?: MarketObservation
  slots: Slot[]
  archive: Pick<Slot, 'id' | 'qty' | 'cost' | 'realized'>[]
  orders: Order[]
}

export type Dashboard = Account | { authenticated: false }
export type Preview = {
  slot: string; holding: string; qty: string; target: string; profit: string; percent: string
}
export type Payload = Record<string, string | boolean>
export type Submit = <T>(operation: string, payload: Payload) => Promise<T>

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api/' + path, { credentials: 'same-origin', ...init })
  if (!response.ok) {
    const error = await response.json().catch(() => null) as { detail?: unknown } | null
    throw new ApiError(response.status, typeof error?.detail === 'string' ? error.detail : 'Request failed. Please try again.')
  }
  return response.json() as Promise<T>
}
