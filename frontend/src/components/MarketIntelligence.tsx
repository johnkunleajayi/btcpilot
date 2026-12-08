import { useEffect, useState } from 'react'
import type { MarketObservation } from '../api/paper'
import { format } from '../format'

const dateTime = new Intl.DateTimeFormat('en-NG', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Africa/Lagos',
})
const scheduleSeconds = 15 * 60
const signals = {
  unavailable: 'Market data unavailable',
  paused: 'Automatic buying paused',
  waiting_dip: 'Waiting for a qualifying 2% dip',
  waiting_rebound: 'Dip met · waiting for a 0.5% rebound',
  opportunity: 'Qualifying buy opportunity detected',
  used: 'Recovery detected · already used',
} as const

function Time({ timestamp }: { timestamp?: number | null }) {
  if (timestamp == null) return <>—</>
  const date = new Date(timestamp * 1000)
  return <time dateTime={date.toISOString()}>{dateTime.format(date)} WAT</time>
}

export function MarketIntelligence({ market, live }: { market?: MarketObservation; live: boolean }) {
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000))
  useEffect(() => {
    const id = window.setInterval(() => setNow(Math.floor(Date.now() / 1000)), 30_000)
    return () => window.clearInterval(id)
  }, [])
  const freshness = market?.freshness === 'fresh' && market.observed_at != null &&
    now - market.observed_at >= scheduleSeconds ? 'stale' : market?.freshness ?? 'unavailable'
  const condition = freshness === 'fresh' ? market?.condition : 'unavailable'
  const signal = market?.signal === 'paused' ? 'paused' :
    freshness === 'fresh' ? market?.signal ?? 'unavailable' : 'unavailable'
  const indicative = market?.quote_quality === 'indicative' || market?.quote_source === 'ticker'
  const dipMet = condition === 'waiting_rebound' || condition === 'opportunity'
  const next = market?.next_at == null ? undefined :
    Math.max(market.next_at, (Math.floor(now / scheduleSeconds) + 1) * scheduleSeconds)

  return <section aria-labelledby="market-heading" className="rounded-xl border border-border bg-panel p-5 sm:p-6">
    <header className="flex flex-wrap items-start justify-between gap-x-5 gap-y-2">
      <div>
        <h2 id="market-heading" className="text-2xl font-semibold">BTC/NGN Market Intelligence</h2>
        <p className="mt-1 text-sm text-text/75">Quidax · NGN per BTC{live ? '' : ' · Paper execution uses simulated prices'}</p>
      </div>
      <span className={`rounded-full border px-3 py-1 text-sm font-medium ${freshness === 'stale'
        ? 'border-amber-300/50 text-amber-200' : 'border-border text-accent'}`}>
        {freshness === 'fresh' ? 'Latest snapshot' : freshness === 'stale' ? 'Stale snapshot' : 'No snapshot'}
      </span>
    </header>

    <dl className="mt-5 grid gap-3 sm:grid-cols-3">
      {([
        ['Last traded', market?.last, 'text-text'],
        [indicative ? 'Reference ask' : 'Best ask · buy', market?.ask, 'text-accent'],
        [indicative ? 'Reference bid' : 'Best bid · sell', market?.bid, 'text-amber-200'],
      ] as const).map(([label, price, color]) =>
        <div key={label} className="rounded-lg border border-border bg-background/40 p-3 sm:p-4">
          <dt className="text-sm text-text/75">{label}</dt>
          <dd className={`mt-1 break-words text-xl font-semibold tabular-nums ${color}`}>{format(price ?? null)}</dd>
        </div>)}
    </dl>
    {indicative && <p className="mt-2 text-xs text-text/75">
      Quidax ticker prices are indicative. Live orders require fresh order-book depth.
    </p>}
    {market?.quote_quality === 'unavailable' && freshness !== 'unavailable' &&
      <p className="mt-2 text-xs text-text/75">Bid and ask unavailable. Live orders require fresh order-book depth.</p>}

    <div className="mt-5 rounded-lg border border-border p-4">
      <h3 className="text-sm font-medium text-text/75">Next buy signal · Quidax</h3>
      <p className="mt-1 font-semibold text-accent">{signals[signal]}</p>
      {freshness === 'fresh' && condition === 'unavailable' &&
        <p className="mt-1 text-sm text-text/75">Finalized one-minute candle history is incomplete or unavailable.</p>}
      {signal === 'paused' && condition && condition !== 'unavailable' &&
        <p className="mt-1 text-sm text-text/75">{signals[condition]}</p>}
      <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-3">
        <div><dt className="text-text/75">Rolling 60-minute high</dt>
          <dd className="mt-1 tabular-nums">{format(market?.high ?? null)}</dd></div>
        <div><dt className="text-text/75">Dip threshold · −2%</dt>
          <dd className="mt-1 tabular-nums">{format(market?.dip ?? null)}{dipMet && ' · Met'}</dd></div>
        <div><dt className="text-text/75">Rebound threshold · +0.5%</dt>
          <dd className="mt-1 tabular-nums">{format(market?.rebound ?? null)}{condition === 'opportunity' && ' · Met'}</dd></div>
      </dl>
    </div>

    <dl className="mt-4 grid gap-3 text-xs text-text/75 sm:grid-cols-3">
      <div><dt>Prices observed</dt><dd className="mt-1 text-text"><Time timestamp={market?.observed_at} /></dd></div>
      <div><dt>Last successful evaluation</dt><dd className="mt-1 text-text"><Time timestamp={market?.evaluated_at} /></dd></div>
      <div><dt>Next scheduled evaluation · estimated</dt><dd className="mt-1 text-text"><Time timestamp={next} /></dd></div>
    </dl>
  </section>
}

