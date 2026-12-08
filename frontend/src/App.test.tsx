import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { DashboardPage } from './pages/DashboardPage'

const account = {
  authenticated: true, csrf: 'test-csrf', reset_id: 'request-id', consent: true,
  buy: false, sell: true, available: '95000', reserved: '0', btc: '0.0001',
  slots: Array.from({ length: 3 }, (_, index) => ({
    id: String(index), holding: index === 0 ? 'holding' : null, budget: '5000',
    qty: index === 0 ? '0.0001' : '0', cost: '5000', realized: '0',
    buy_fee: '0.0000001', sell_target: index === 0 ? '52000000' : null,
    estimated: '3.24', average_buy: '50000000',
  })),
  archive: [], orders: [],
}

function mockApi(dashboard = account) {
  return vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith('/dashboard')) return Response.json(dashboard)
    if (url.endsWith('/buy')) dashboard.buy = JSON.parse(String(options?.body)).enable
    if (url.endsWith('/preview')) {
      return Response.json({ qty: '0.0001', target: '49000000', slot: '0',
        holding: 'holding', profit: '-104.90', percent: '-2.098' })
    }
    return Response.json({ ok: true })
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('links the signed-out user to Google through the same-origin API', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ authenticated: false })))
  render(<DashboardPage />)
  expect((await screen.findByRole('link', { name: 'Sign in with Google' })).getAttribute('href'))
    .toBe('/api/auth/google')
})

test('renders three positions and toggles Buy independently with CSRF', async () => {
  const fetchMock = mockApi(structuredClone(account))
  vi.stubGlobal('fetch', fetchMock)
  render(<DashboardPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Start Buy' }))
  await screen.findByRole('button', { name: 'Stop Buy' })
  expect(screen.getByRole('button', { name: 'Stop Sell' })).toBeTruthy()
  expect(screen.getAllByRole('heading', { name: /^Position \d$/ })).toHaveLength(3)
  expect(fetchMock).toHaveBeenCalledWith('/api/action/buy', expect.objectContaining({
    body: '{"enable":true}', headers: expect.objectContaining({ 'X-CSRF-Token': 'test-csrf' }),
  }))
})

test('shows a loss preview before saving a holding-specific sell override', async () => {
  const fetchMock = mockApi()
  vi.stubGlobal('fetch', fetchMock)
  render(<DashboardPage />)
  fireEvent.change(await screen.findByLabelText('Target (NGN/BTC)'), { target: { value: '49000000' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview target' }))
  expect(await screen.findByText(/Estimated net P&L.*-2.10%/)).toBeTruthy()
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/target'))).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Save sell target' }))
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/action/target', expect.objectContaining({
    body: '{"slot":"0","holding":"holding","price":"49000000"}',
  })))
})

test('sends an exact allocation string with its reset id', async () => {
  const fetchMock = mockApi()
  vi.stubGlobal('fetch', fetchMock)
  render(<DashboardPage />)
  fireEvent.change(await screen.findByLabelText('New allocation (NGN)'), { target: { value: '15000.01' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reset allocation' }))
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/action/reset', expect.objectContaining({
    body: '{"allocation":"15000.01","reset_id":"request-id"}',
  })))
})
