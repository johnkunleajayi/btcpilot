import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import type { Order } from '../api/paper'
import { OrderHistory } from './OrderHistory'

afterEach(cleanup)

const sample: Order = {
  id: 'one', side: 'sell', qty: '0.00005', filled_qty: '0.00005', status: 'filled', limit: '75669987',
  position: 1, exchange_id: 'exchange-identifier', remaining: '0', average_price: '75670000',
  average_source: 'fills', trade_value: '3783.50', realized_pnl: '74.19', realized_modeled: true,
  fees: [{ currency: 'BTC', amount: '0.00000005', source: 'modeled' }],
  history_time: { at: '2026-12-12T23:05:00+00:00', source: 'exchange_fill' }, history_times: [],
}

test('shows compact Live execution details, WAT date rollover, and secondary exchange ID', () => {
  const { container } = render(<OrderHistory live orders={[sample]} />)
  expect(screen.getByText(/13 Dec 2026.*00:05:00 WAT/)).toBeTruthy()
  expect(screen.getByText(/Latest Quidax fill/)).toBeTruthy()
  expect(screen.getByText('Average execution price')).toBeTruthy()
  expect(screen.getByText('Fee 0.00000005 BTC · modeled')).toBeTruthy()
  expect(screen.getByText(/Realized P&L ₦74.19/)).toBeTruthy()
  const details = container.querySelector('details')!
  expect(details.open).toBe(false)
  expect(details.querySelector('summary')?.textContent).not.toContain('exchange-identifier')
  expect(details.querySelector('summary .grid')?.className).toContain('sm:grid-cols-2')
  fireEvent.click(details.querySelector('summary')!)
  expect(details.open).toBe(true)
  expect(screen.getByText(/Exchange order ID · exchange-identifier/)).toBeTruthy()
})

test('qualifies a historical timestamp and pending prices, and keeps simulation explicit', () => {
  const historical = { ...sample, history_time: { at: sample.history_time!.at, source: 'submission_attempt' as const } }
  const pending = { ...sample, id: 'two', status: 'submitted', average_price: null, trade_value: null,
    realized_pnl: null, history_time: null, fees: [] }
  const { rerender } = render(<OrderHistory live orders={[pending, historical]} />)
  expect(screen.getByText('Limit price')).toBeTruthy()
  expect(screen.getAllByText('Execution date and time unavailable')).toHaveLength(2)
  expect(screen.getByText(/Submission attempted/)).toBeTruthy()
  rerender(<OrderHistory live={false} orders={[{ ...sample, history_time: {
    at: sample.history_time!.at, source: 'simulated_quote',
  }, fees: [{ currency: 'NGN', amount: '3.78', source: 'simulated' }] }]} />)
  expect(screen.getByText(/Latest simulated fill/)).toBeTruthy()
  expect(screen.getByText(/Simulated realized P&L/)).toBeTruthy()
})
