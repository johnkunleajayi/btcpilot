import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { DashboardPage } from './pages/DashboardPage'

const account = {
  profile: { id: 'account-id', display_name: 'Ada Pilot', email: 'ada@example.com',
    photo_url: 'https://lh3.googleusercontent.com/example' },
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

function mockApi(dashboard: Omit<typeof account, 'profile'> & { profile: { id: string; display_name: string; email: string; photo_url: string | null } } = account) {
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
  expect(screen.queryByRole('button', { name: 'Account menu' })).toBeNull()
  expect((await screen.findByRole('link', { name: 'Sign in with Google' })).getAttribute('href'))
    .toBe('/api/auth/google')
  expect(screen.getByRole('heading', { name: 'BTC/NGN candlestick chart' })).toBeTruthy()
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

test('displays the authenticated Google profile and supports keyboard and outside dismissal', async () => {
  vi.stubGlobal('fetch', mockApi())
  render(<DashboardPage />)
  const trigger = await screen.findByRole('button', { name: 'Account menu' })
  expect(trigger.textContent).toContain('Ada Pilot')
  expect(trigger.querySelector('img')?.getAttribute('src')).toBe(account.profile.photo_url)
  fireEvent.keyDown(trigger, { key: 'ArrowDown' })
  expect(screen.getByText('ada@example.com')).toBeTruthy()
  const signOut = screen.getByRole('button', { name: 'Sign out' })
  expect(document.activeElement).toBe(signOut)
  fireEvent.keyDown(signOut, { key: 'Escape' })
  expect(trigger.getAttribute('aria-expanded')).toBe('false')
  expect(document.activeElement).toBe(trigger)
  fireEvent.click(trigger)
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull()
})

test('uses initials when the Google photo is missing or fails to load', async () => {
  vi.stubGlobal('fetch', mockApi())
  const page = render(<DashboardPage />)
  const button = await screen.findByRole('button', { name: 'Account menu' })
  fireEvent.error(button.querySelector('img')!)
  expect(button.textContent).toContain('AP')
  page.unmount()
  vi.stubGlobal('fetch', mockApi({ ...account, profile: { ...account.profile, photo_url: null } }))
  render(<DashboardPage />)
  expect((await screen.findByRole('button', { name: 'Account menu' })).textContent).toContain('AP')
})

test('signs out through the existing CSRF-protected action', async () => {
  const fetchMock = mockApi()
  vi.stubGlobal('fetch', fetchMock)
  render(<DashboardPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Account menu' }))
  fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
  await screen.findByRole('link', { name: 'Sign in with Google' })
  expect(screen.queryByRole('button', { name: 'Account menu' })).toBeNull()
  expect(fetchMock).toHaveBeenCalledWith('/api/action/logout', expect.objectContaining({
    method: 'POST', headers: expect.objectContaining({ 'X-CSRF-Token': 'test-csrf' }),
  }))
})

test('clears the authenticated profile when the server reports an expired session', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/dashboard')
    ? Response.json(account)
    : Response.json({ detail: 'Sign in to continue' }, { status: 401 })))
  render(<DashboardPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Start Buy' }))
  await screen.findByRole('link', { name: 'Sign in with Google' })
  expect(screen.getByRole('alert').textContent).toContain('Your session has expired')
  expect(screen.queryByRole('button', { name: 'Account menu' })).toBeNull()
})

test('Live mode displays provider balances and sends Live controls to their own route', async () => {
  const liveAccount = { ...account, buy: false, sell: false, live: true,
    available: '123456.78', btc: '0.00321', connection: 'connected',
    connected: true, can_connect: true, execution_enabled: true, wallet_at: 1796731563 }
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.startsWith('/api/chart/')) return Response.json({}, { status: 502 })
    if (url.endsWith('dashboard?mode=live')) return Response.json(liveAccount)
    if (url.endsWith('/dashboard')) return Response.json(account)
    if (url.endsWith('/live/action/buy')) liveAccount.buy = JSON.parse(String(options?.body)).enable
    return Response.json({ ok: true })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<DashboardPage />)
  await screen.findByRole('heading', { name: 'Paper wallet' })
  const chart = screen.getByRole('region', { name: 'BTC/NGN candlestick chart' })
  expect(chart.previousElementSibling?.textContent).toContain('BTC/NGN Market Intelligence')
  expect(chart.nextElementSibling?.textContent).toContain('Positions')
  await screen.findByRole('button', { name: 'Retry chart' })
  fireEvent.click(screen.getByRole('button', { name: 'Live' }))
  await screen.findByRole('heading', { name: 'Quidax wallet' })
  expect(screen.getByRole('region', { name: 'BTC/NGN candlestick chart' })).toBe(chart)
  expect(screen.getByRole('button', { name: 'Retry chart' })).toBeTruthy()
  expect(screen.getByText('0.00321')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Start Buy' }))
  await screen.findByRole('button', { name: 'Stop Buy' })
  expect(fetchMock).toHaveBeenCalledWith('/api/live/action/buy', expect.objectContaining({
    body: '{"enable":true}',
  }))
  fireEvent.click(screen.getByRole('button', { name: 'Paper' }))
  await screen.findByRole('heading', { name: 'Paper wallet' })
  expect(screen.queryByText('0.00321')).toBeNull()
})
