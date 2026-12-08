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
}

type Fill = { qty: string; price: string; fee: string; currency: string }
type Order = {
  id: string; side: 'buy' | 'sell'; qty: string; status: string; limit: string
  exchange_id: string | null; remaining: string; fills: Record<string, Fill>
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
