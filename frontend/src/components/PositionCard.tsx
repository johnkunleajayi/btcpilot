import { useState } from 'react'
import type { Preview, Slot, Submit } from '../api/paper'
import { format } from '../format'
import { Metric } from './Metric'

export function PositionCard({ slot, index, busy, submit }: {
  slot: Slot; index: number; busy: boolean; submit: Submit
}) {
  const [price, setPrice] = useState(slot.sell_target ?? '')
  const [preview, setPreview] = useState<Preview>()
  const canSetTarget = slot.holding && slot.sell_target !== null

  return <article className="min-w-0 rounded-lg border border-border p-4">
    <h3 className="mb-2 text-lg font-semibold">Position {index + 1}</h3>
    <dl className="mb-4 text-sm">
      <Metric title="Budget">{format(slot.budget)}</Metric>
      <Metric title="Held BTC">{slot.qty}</Metric>
      <Metric title="Average buy">{format(slot.average_buy)}</Metric>
      <Metric title="Buy fee">{slot.buy_fee} BTC{slot.buy_fee_ngn && Number(slot.buy_fee_ngn) > 0
        ? ' + ' + format(slot.buy_fee_ngn) : ''}</Metric>
      <Metric title="Cost basis">{format(slot.cost)}</Metric>
      <Metric title="Sell target">{format(slot.sell_target)}</Metric>
      <Metric title="Est. net P&amp;L at last bid">{format(slot.estimated)}</Metric>
      <Metric title="Realized P&amp;L">{format(slot.realized)}</Metric>
    </dl>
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
      <p>Estimated net P&amp;L {format(preview.profit)} ({Number(preview.percent).toFixed(2)}%)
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
