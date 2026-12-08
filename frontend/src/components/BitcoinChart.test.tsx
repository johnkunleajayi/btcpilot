import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { BitcoinChart } from './BitcoinChart'

vi.mock('./CandlestickCanvas', () => ({
  default: ({ candles }: { candles: { close: number }[] }) =>
    <div aria-label="Rendered BTC/NGN candles">{candles.at(-1)?.close}</div>,
}))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('loads and switches all five timeframes without authentication credentials', async () => {
  const fetchMock = vi.fn(async (url: string) => Response.json({
    timeframe: url.split('/').at(-1), price: 70034567, price_source: 'ticker', fetched_at: 1796757510,
    candles: [{ time: 1796757360, open: 70000000, high: 71000000, low: 69500000, close: 70100000, volume: 1 }],
  }))
  vi.stubGlobal('fetch', fetchMock)
  render(<BitcoinChart />)
  expect(await screen.findByText('₦70,034,567.00')).toBeTruthy()
  expect(await screen.findByLabelText('Rendered BTC/NGN candles')).toBeTruthy()
  for (const frame of ['1m', '5m', '15m', '1h', '4h']) {
    const button = screen.getByRole('button', { name: frame })
    fireEvent.click(button)
    expect(button.getAttribute('aria-pressed')).toBe('true')
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/chart/btcngn/' + frame,
      expect.objectContaining({ credentials: 'omit' })))
  }
})

test('shows a retry on errors and an empty response without fabricated candles', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({}, { status: 502 }))
    .mockResolvedValueOnce(Response.json({ timeframe: '15m', candles: [], delayed: false, price: null, fetched_at: 1796757510 }))
  vi.stubGlobal('fetch', fetchMock)
  render(<BitcoinChart />)
  fireEvent.click(await screen.findByRole('button', { name: 'Retry chart' }))
  expect(await screen.findByText(/No BTC\/NGN candles/)).toBeTruthy()
  expect(screen.queryByLabelText('Rendered BTC/NGN candles')).toBeNull()
})

