import { lazy, Suspense, useEffect, useId, useState } from 'react'
import { format } from '../format'

const Canvas = lazy(() => import('./CandlestickCanvas'))
const timeframes = ['1m', '5m', '15m', '1h', '4h'] as const
type Timeframe = typeof timeframes[number]
export type ChartCandle = { time: number; open: number; high: number; low: number; close: number; volume: number }
type Snapshot = {
  timeframe: Timeframe
  candles: ChartCandle[]
  price: number | null
  price_source: 'ticker' | 'candle'
  latest_time: number | null
  fetched_at: number
  delayed: boolean
}
type ChartState = { timeframe: Timeframe; data?: Snapshot; failed?: boolean }
const dateTime = new Intl.DateTimeFormat('en-NG', {
  day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
})

export function BitcoinChart() {
  const headingId = useId()
  const [timeframe, setTimeframe] = useState<Timeframe>('15m')
  const [result, setResult] = useState<ChartState>()
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const lifetime = new AbortController()
    let timer = 0
    const poll = async () => {
      if (document.visibilityState !== 'hidden') {
        try {
          const response = await fetch('/api/chart/btcngn/' + timeframe, {
            credentials: 'omit', signal: lifetime.signal, headers: { Accept: 'application/json' },
          })
          if (!response.ok) throw new Error('Market data unavailable')
          const data = await response.json() as Snapshot
          if (!Array.isArray(data.candles) || data.timeframe !== timeframe) throw new Error('Invalid market data')
          if (!lifetime.signal.aborted) setResult({ timeframe, data })
        } catch {
          if (!lifetime.signal.aborted) setResult(previous => ({
            timeframe, failed: true, data: previous?.timeframe === timeframe ? previous.data : undefined,
          }))
        }
      }
      if (!lifetime.signal.aborted) timer = window.setTimeout(() => void poll(), 45_000)
    }
    void poll()
    return () => {
      lifetime.abort()
      window.clearTimeout(timer)
    }
  }, [timeframe, retry])

  const resultForFrame = result?.timeframe === timeframe ? result : undefined
  const data = resultForFrame?.data
  const hasCandles = Boolean(data?.candles.length)
  const delayed = data?.delayed || (hasCandles && resultForFrame?.failed)
  const status = delayed ? 'Delayed data' : hasCandles ? 'Quidax market data' :
    resultForFrame?.failed ? 'Data unavailable' : data ? 'No candles' : 'Loading data'
  const placeholder = resultForFrame?.failed ? 'Quidax candles could not be loaded.' :
    data ? 'No BTC/NGN candles are available for this interval.' : 'Loading BTC/NGN candles…'

  return <section aria-labelledby={headingId} className="min-w-0 overflow-hidden rounded-xl border border-border bg-panel">
    <header className="flex flex-wrap items-end justify-between gap-4 px-4 py-5 sm:px-6">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id={headingId} className="text-xl font-semibold tracking-tight sm:text-2xl">BTC/NGN candlestick chart</h2>
          <span role="status" className={`rounded-full border px-2.5 py-1 text-xs font-medium ${delayed
            ? 'border-amber-300/45 text-amber-200' : 'border-border text-accent'}`}>{status}</span>
        </div>
        <p className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="break-words text-3xl font-semibold tracking-tight tabular-nums sm:text-4xl">
            {format(data?.price != null ? String(data.price) : null)}
          </span>
          <span className="text-xs text-text/70">
            {data?.price_source === 'ticker' ? 'Last traded price' : 'Latest candle price'} · NGN per BTC
          </span>
        </p>
      </div>
      <div role="group" aria-label="Candle timeframe" className="flex max-w-full flex-wrap gap-1 rounded-lg border border-border bg-background p-1">
        {timeframes.map(frame => <button key={frame} type="button" aria-pressed={timeframe === frame}
          onClick={() => setTimeframe(frame)}
          className="min-w-10 bg-transparent px-2 py-1.5 text-xs text-text/75 hover:text-text focus-visible:outline-2 focus-visible:outline-accent aria-pressed:bg-accent aria-pressed:text-background">
          {frame}
        </button>)}
      </div>
    </header>
    <div className="relative min-w-0 border-y border-border bg-background">
      {data?.candles.length ? <Suspense fallback={<div className="grid h-86 place-items-center text-sm text-text/70">Loading chart…</div>}>
        <Canvas key={timeframe} candles={data.candles} />
      </Suspense> : <div className="grid h-86 content-center justify-items-center gap-4 px-6 text-center text-sm text-text/75 sm:h-105">
        <p>{placeholder}</p>
        {resultForFrame?.failed && <button type="button" onClick={() => {
          setResult(undefined)
          setRetry(value => value + 1)
        }}>Retry chart</button>}
      </div>}
    </div>
    <footer className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2 px-4 py-3 text-xs text-text/65 sm:px-6">
      <span>{data ? `Quidax · Checked ${dateTime.format(data.fetched_at * 1000)} UTC` : 'Quidax BTC/NGN'}</span>
      <span>
        <a href="https://www.tradingview.com/" className="text-text/75">TradingView Lightweight Charts™</a>
        {' · Copyright © 2025 TradingView, Inc. · '}
        <a href="/licenses/lightweight-charts.txt" className="text-text/75">License</a>
      </span>
    </footer>
  </section>
}

