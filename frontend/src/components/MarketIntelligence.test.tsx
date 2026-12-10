import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { MarketObservation, Slot } from '../api/paper'
import { MarketIntelligence } from './MarketIntelligence'
import { PositionCard } from './PositionCard'

const now = 1796778000
const market: MarketObservation = {
  last: '70000000', ask: '70100000', bid: '69900000', high: '72000000',
  dip: '70560000', rebound: '69345000', condition: 'waiting_rebound',
  signal: 'waiting_rebound', freshness: 'fresh', observed_at: now - 1,
  evaluated_at: now, next_at: now + 900,
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

test('formats Quidax prices, exact server thresholds, dip status and WAT timestamps', () => {
  vi.spyOn(Date, 'now').mockReturnValue(now * 1000)
  render(<MarketIntelligence market={market} live={false} />)
  expect(screen.getByRole('heading', { name: 'BTC/NGN Market Intelligence' })).toBeTruthy()
  expect(screen.getByText('₦70,000,000.00')).toBeTruthy()
  expect(screen.getByText('₦70,560,000.00 · Met')).toBeTruthy()
  expect(screen.getByText('₦69,345,000.00')).toBeTruthy()
  expect(screen.getByText('Dip met · waiting for a 0.5% rebound')).toBeTruthy()
  expect(screen.getAllByText(/WAT$/)).toHaveLength(3)
  expect(screen.getByText(/Paper execution uses simulated prices/)).toBeTruthy()
})

test('marks an aged snapshot stale and removes the actionable signal', () => {
  vi.spyOn(Date, 'now').mockReturnValue((now + 900) * 1000)
  render(<MarketIntelligence market={{ ...market, signal: 'opportunity', condition: 'opportunity' }} live />)
  expect(screen.getByText('Stale snapshot')).toBeTruthy()
  expect(screen.getByText('Market data unavailable')).toBeTruthy()
  expect(screen.queryByText('Qualifying buy opportunity detected')).toBeNull()
  expect(screen.getByText('₦69,900,000.00')).toBeTruthy()
})

test('labels ticker quotes as reference prices and explains unavailable candle signals', () => {
  vi.spyOn(Date, 'now').mockReturnValue(now * 1000)
  render(<MarketIntelligence market={{ ...market, quote_source: 'ticker', quote_quality: 'indicative',
    signal: 'unavailable', condition: 'unavailable', high: null, dip: null, rebound: null }} live />)
  expect(screen.getByText('Reference bid')).toBeTruthy()
  expect(screen.getByText('Reference ask')).toBeTruthy()
  expect(screen.getByText('₦69,900,000.00')).toBeTruthy()
  expect(screen.getByText(/Live orders require fresh order-book depth/)).toBeTruthy()
  expect(screen.getByText(/Finalized one-minute candle history is incomplete or unavailable/)).toBeTruthy()
})

test('distinguishes retained BTC value from modeled realized profit and the remaining exposure allowance', () => {
  const slot: Slot = {
    id: 'one', holding: null, budget: '5000', qty: '0', cost: '0', realized: '74.186285',
    buy_fee: '0', sell_target: null, estimated: null, average_buy: null,
    disposed_cost: '0', retained_qty: '0.00000989', retained_cost: '732.969155',
    retained_value: '748.376', buying_allowance: '4267.030845', realized_modeled: true,
  }
  render(<PositionCard slot={slot} index={0} busy={false} submit={vi.fn()} />)
  expect(screen.getByText('Realized P&L (modeled fees)')).toBeTruthy()
  expect(screen.getByText('₦74.19')).toBeTruthy()
  expect(screen.getByText('Retained BTC estimated value')).toBeTruthy()
  expect(screen.getByText('₦748.38')).toBeTruthy()
  expect(screen.getByText('₦732.97')).toBeTruthy()
  expect(screen.getByText('₦4,267.03')).toBeTruthy()
  expect(screen.getByText('Awaiting purchase')).toBeTruthy()
})

test('shows awaiting purchase for empty positions and Quidax P&L for managed holdings', () => {
  const base: Slot = {
    id: 'one', holding: null, budget: '5000', qty: '0', cost: '0', realized: '0',
    buy_fee: '0', sell_target: null, estimated: null, average_buy: null,
  }
  render(<>
    <PositionCard slot={base} index={0} marketBid={market.bid} busy={false} submit={vi.fn()} />
    <PositionCard slot={{ ...base, id: 'two', holding: 'holding', cost: '5000', qty: '0.00008',
      average_buy: '68000000', sell_target: '72000000', market_profit: '50', market_return: '1' }}
      index={1} marketBid={market.bid} busy={false} submit={vi.fn()} />
  </>)
  const [empty, held] = screen.getAllByRole('article')
  expect(within(empty).getByText('Awaiting purchase')).toBeTruthy()
  expect(within(empty).queryByRole('progressbar')).toBeNull()
  expect(within(held).getByText('₦69,900,000.00')).toBeTruthy()
  expect(within(held).getByText('₦50.00')).toBeTruthy()
  expect(within(held).getByRole('progressbar').getAttribute('value')).toBe('1')
})

