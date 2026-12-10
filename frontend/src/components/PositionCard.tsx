import { useState } from 'react'
import type { Preview, Slot, Submit } from '../api/paper'
import { format } from '../format'
import { Metric } from './Metric'

export function PositionCard({ slot, index, marketBid, busy, submit }: {
  slot: Slot; index: number; marketBid?: string | null; busy: boolean; submit: Submit
}) {
  const [price, setPrice] = useState(slot.sell_target ?? '')
  const [preview, setPreview] = useState<Preview>()
  const holding = Number(slot.qty) > 0
  const live = slot.disposed_cost != null
  const hasRetained = Number(slot.retained_qty ?? '0') > 0
  const canSetTarget = slot.holding && slot.sell_target !== null
  const marketReturn = slot.market_return == null ? null : Number(slot.market_return)

  return <article className="min-w-0 rounded-lg border border-border p-4">
    <h3 className="mb-2 text-lg font-semibold">Position {index + 1}</h3>
    <dl className="mb-4 text-sm">
      <Metric title="Budget">{format(slot.budget)}</Metric>
      <Metric title="Held BTC">{slot.qty}</Metric>
      {!holding && <Metric title="Sell target">Awaiting purchase</Metric>}
      {holding && <>
        <Metric title="Average buy">{format(slot.average_buy)}</Metric>
        <Metric title="Buy fee">{slot.buy_fee} BTC{slot.buy_fee_ngn && Number(slot.buy_fee_ngn) > 0
          ? ' + ' + format(slot.buy_fee_ngn) : ''}</Metric>
        <Metric title="Cost basis">{format(slot.cost)}</Metric>
        <Metric title="Sell target · NGN/BTC">{format(slot.sell_target)}</Metric>
        <Metric title="Best bid · Quidax snapshot">{format(marketBid ?? null)}</Metric>
        {live && <Metric title="Basis of BTC to be disposed of">{format(slot.disposed_cost ?? null)}</Metric>}
        <Metric title={live ? 'Est. P&L on sale at snapshot bid' : 'Est. net P&L at snapshot bid'}>{format(slot.market_profit ?? null)}</Metric>
      </>}
      <Metric title={slot.realized_modeled ? 'Realized P&L (modeled fees)' : 'Realized P&L'}>{format(slot.realized)}</Metric>
      {hasRetained && <>
        <Metric title="Retained BTC">{slot.retained_qty}</Metric>
        <Metric title="Retained BTC cost basis">{format(slot.retained_cost ?? null)}</Metric>
        <Metric title="Retained BTC estimated value">{format(slot.retained_value ?? null)}</Metric>
      </>}
      {live && <Metric title="New buy exposure allowance">{format(slot.buying_allowance ?? null)}</Metric>}
    </dl>
    {holding && marketReturn !== null && <div className="mb-4 grid gap-2 text-sm">
      <label className="grid gap-2">
        <span className="flex flex-wrap justify-between gap-1 text-text/75">
          <span>Progress toward 2% net profit</span>
          <span className="tabular-nums text-text">{marketReturn.toFixed(2)}%</span>
        </span>
        <progress className="h-2 w-full accent-accent" max={2} value={Math.max(0, Math.min(2, marketReturn))} />
      </label>
    </div>}
    {canSetTarget && <form className="grid gap-3" onSubmit={async event => {
      event.preventDefault()
      setPreview(undefined)
      try {
        setPreview(await submit<Preview>('preview', {
          slot: slot.id, holding: slot.holding!, price: price || slot.sell_target!,
        }))
      } catch { /* The dashboard shows the API error. */ }
    }}>
      <label className="grid gap-2 text-sm">Target (NGN/BTC)
        <input type="number" required min="1" step="1" value={price || slot.sell_target || ''}
          onChange={event => { setPrice(event.target.value); setPreview(undefined) }} />
      </label>
      <button disabled={busy}>Preview target</button>
    </form>}
    {preview && <div className="mt-4 grid gap-3" aria-live="polite">
      <p>{live ? 'Estimated net P&L on sale' : 'Estimated net P&L'} {format(preview.profit)} ({Number(preview.percent).toFixed(2)}%)
        at {format(preview.target)} per BTC.</p>
      <button disabled={busy} onClick={async () => {
        try {
          await submit('target', { slot: preview.slot, holding: preview.holding, price: preview.target })
          setPreview(undefined)
        } catch { /* Keep the estimate visible if saving fails. */ }
      }}>Save sell target</button>
    </div>}
  </article>
}
