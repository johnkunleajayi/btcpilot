import { useEffect, useState } from 'react'
import { api, ApiError, type Dashboard, type Payload, type Submit } from '../api/paper'
import { AccountMenu } from '../components/AccountMenu'
import { BitcoinChart } from '../components/BitcoinChart'
import { MarketIntelligence } from '../components/MarketIntelligence'
import { Metric } from '../components/Metric'
import { PositionCard } from '../components/PositionCard'
import { format } from '../format'

const panel = 'rounded-xl border border-border bg-panel p-5 sm:p-6'
const label = 'grid gap-2 text-sm'

export function DashboardPage() {
  const [account, setAccount] = useState<Dashboard>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [agreed, setAgreed] = useState(false)
  const [allocation, setAllocation] = useState('')

  const live = account?.authenticated && account.live === true

  async function load(mode = live ? 'live' : 'paper') {
    setAccount(await api<Dashboard>(mode === 'live' ? 'dashboard?mode=live' : 'dashboard'))
  }

  async function changeMode(mode: 'paper' | 'live') {
    setBusy(true)
    setError('')
    try {
      await load(mode)
      setAllocation('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not change trading mode')
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => { void load().catch((err: Error) => setError(err.message)) }, [])

  const submit: Submit = async <T,>(operation: string, payload: Payload) => {
    if (!account?.authenticated) throw new Error('Sign in to continue')
    setBusy(true)
    setError('')
    try {
      const path = operation === 'connect' || operation === 'disconnect'
        ? 'live/credential/' + operation
        : (live && operation !== 'logout' ? 'live/action/' : 'action/') + operation
      const value = await api<T>(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': account.csrf },
        body: JSON.stringify(payload),
      })
      if (operation === 'logout') setAccount({ authenticated: false })
      else if (operation !== 'preview') await load()
      return value
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAccount({ authenticated: false })
        setError('Your session has expired. Sign in again to continue.')
      } else {
        setError(err instanceof Error ? err.message : 'Request failed')
      }
      throw err
    } finally {
      setBusy(false)
    }
  }

  function perform(operation: string, payload: Payload) {
    void submit(operation, payload).catch(() => undefined)
  }

  return <main className="mx-auto grid max-w-6xl gap-5 px-4 py-10 sm:px-8">
    <header className="mb-2 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-4xl font-bold tracking-tight sm:text-6xl">BTCPilot</h1>
        <p className="mt-2 text-sm text-text/75 sm:text-base">BTC/NGN {live ? 'live' : 'paper'} trading</p>
      </div>
      {account?.authenticated &&
        <AccountMenu profile={account.profile} busy={busy} onSignOut={() => perform('logout', {})} />}
    </header>
    {error && <p role="alert" className="rounded-lg border border-red-400/60 bg-panel p-3 text-red-200">{error}</p>}
    {!account && !error && <p role="status">Loading account…</p>}
    {account && !account.authenticated && <>
      <section className={panel}>
        <p className="mb-3">Sign in to manage your paper wallet and positions.</p>
        <a href="/api/auth/google">Sign in with Google</a>
      </section>
      <BitcoinChart />
    </>}
    {account?.authenticated && <>
      <div role="group" aria-label="Trading mode" className="flex gap-2">
        <button disabled={busy} aria-pressed={!live} onClick={() => void changeMode('paper')}>Paper</button>
        <button disabled={busy} aria-pressed={live} onClick={() => void changeMode('live')}>Live</button>
      </div>
      {live && <section className={panel}>
        <h2 className="mb-3 text-2xl font-semibold">Quidax connection</h2>
        <p className="mb-3" role="status">
          {account.connection === 'error' ? 'Connection error' : account.connected ? 'Connected' : 'Disconnected'}
        </p>
        {account.live_error && <p className="mb-3 text-sm text-text/75">{account.live_error}</p>}
        {!account.execution_enabled && <p className="mb-3 text-sm text-text/75">Live order execution is disabled.</p>}
        {account.can_connect && <form className="flex flex-wrap items-end gap-3" onSubmit={event => {
          event.preventDefault()
          const form = event.currentTarget
          const key = new FormData(form).get('api_key')
          form.reset()
          if (typeof key === 'string') perform('connect', { api_key: key.trim() })
        }}>
          <label className={label}>Quidax API key
            <input name="api_key" type="password" autoComplete="off" required maxLength={2048} />
          </label>
          <button disabled={busy}>{account.connected ? 'Replace credentials' : 'Connect Quidax'}</button>
          {account.connected && <>
            <button type="button" disabled={busy} onClick={() => perform('refresh', {})}>Refresh balances</button>
            <button type="button" disabled={busy} onClick={() => perform('disconnect', {})}>Disconnect</button>
          </>}
        </form>}
      </section>}
      <section className={panel}>
        <h2 className="mb-3 text-2xl font-semibold">{live ? 'Quidax wallet' : 'Paper wallet'}</h2>
        <dl className="grid gap-3 sm:grid-cols-3">
          {live && <Metric title="Quidax NGN balance">{format(account.wallet_ngn ?? null)}</Metric>}
          <Metric title={live ? 'Available to trade' : 'Available'}>{format(account.available)}</Metric>
          <Metric title="Reserved">{format(account.reserved)}</Metric>
          <Metric title="BTC">{account.btc ?? '—'}</Metric>
        </dl>
        {live ? account.wallet_at && <p className="my-4 text-sm text-text/75">
          Balances fetched {new Date(account.wallet_at * 1000).toLocaleString()}
        </p> : <p className="my-4 text-sm text-text/75">Paper trades use simulated balances.</p>}
        {!live && !account.consent && <form className="my-4 grid gap-3" onSubmit={event => {
          event.preventDefault()
          perform('consent', { agree: agreed })
        }}>
          <label className="flex gap-2"><input type="checkbox" required checked={agreed}
            onChange={event => setAgreed(event.target.checked)} />
            I authorize automatic paper trades. BTC prices can fall and positions can stay open indefinitely.
          </label>
          <button className="justify-self-start" disabled={busy}>Authorize paper trading</button>
        </form>}
        <div className="flex flex-wrap gap-3">
          <button disabled={busy || (live && !account.buy && !account.execution_enabled)} onClick={() => perform('buy', { enable: !account.buy })}>
            {account.buy ? 'Stop Buy' : 'Start Buy'}
          </button>
          <button disabled={busy || (live && !account.sell && !account.execution_enabled)} onClick={() => perform('sell', { enable: !account.sell })}>
            {account.sell ? 'Stop Sell' : 'Start Sell'}
          </button>
        </div>
      </section>
      <section className={panel}>
        <h2 className="mb-2 text-2xl font-semibold">Allocation</h2>
        <p className="mb-4 text-sm text-text/75">{live ? 'Reset archives positions after orders settle. BTC stays in your Quidax wallet.' :
          'Reset reconciles pending paper orders and archives positions. BTC stays in the paper wallet.'}</p>
        <form className="flex flex-wrap items-end gap-3" onSubmit={event => {
          event.preventDefault()
          perform('reset', { allocation, reset_id: account.reset_id })
        }}>
          <label className={label}>New allocation (NGN)
            <input type="number" required min="15000" step="0.01" value={allocation}
              onChange={event => setAllocation(event.target.value)} />
          </label>
          <button disabled={busy || (live && !account.connected)}>{account.slots.length ? 'Reset allocation' : 'Set allocation'}</button>
        </form>
      </section>
      <MarketIntelligence market={account.market} live={live === true} />
      <BitcoinChart />
      <section className={panel}>
        <h2 className="mb-4 text-2xl font-semibold">Positions</h2>
        {account.slots.length ? <div className="grid gap-4 lg:grid-cols-3">
          {account.slots.map((slot, index) => <PositionCard key={slot.id + ':' + slot.holding + ':' + slot.sell_target}
            slot={slot} index={index} marketBid={account.market?.bid} busy={busy} submit={submit} />)}
        </div> : <p>Set an allocation to create three position budgets.</p>}
      </section>
      <section className={panel}>
        <h2 className="mb-3 text-2xl font-semibold">Order history</h2>
        {account.orders.length ? [...account.orders].reverse().map(order => <details
          key={order.id} className="border-b border-border py-2 last:border-0">
          <summary className="cursor-pointer">
            <span className="capitalize">{order.side}</span> {order.qty} BTC · {order.status} · limit {format(order.limit)}
          </summary>
          <p className="mt-2">{order.exchange_id ?? 'Awaiting exchange order ID'} · {order.remaining} BTC remaining</p>
          {Object.entries(order.fills).map(([id, fill]) => <p key={id}>
            {fill.qty} BTC at {format(fill.price)} · {fill.fee_source === 'modeled' ? 'modeled fee' : 'fee'} {fill.fee} {fill.currency}
          </p>)}
        </details>) : <p>{live ? 'No live orders yet.' : 'No paper orders yet.'}</p>}
      </section>
      {account.archive.length > 0 && <section className={panel}>
        <h2 className="mb-3 text-2xl font-semibold">Archived positions</h2>
        {account.archive.map(slot => <p key={slot.id} className="py-1">{slot.qty} BTC detached · {format(slot.cost)} cost basis · {format(slot.realized)} realized</p>)}
      </section>}

    </>}
  </main>
}
