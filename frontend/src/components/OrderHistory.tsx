import type { Order, OrderTime } from '../api/paper'
import { format } from '../format'

const wat = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Africa/Lagos', day: 'numeric', month: 'short', year: 'numeric',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
const timeLabels = {
  exchange_fill: 'Latest Quidax fill',
  exchange_fill_partial_times: 'Latest recorded Quidax fill · some fill times unavailable',
  simulated_quote: 'Latest simulated fill · quote time',
  exchange_completed: 'Quidax completion',
  simulated_terminal: 'Simulator status recorded',
  reconciled: 'Observed at reconciliation',
  submission_attempt: 'Submission attempted',
  exchange_created: 'Quidax order created',
  simulated_created: 'Simulated order created',
  scheduled_intent: 'Scheduled order intent',
}
const executionSources = new Set(['exchange_fill', 'exchange_fill_partial_times', 'simulated_quote'])
const feeLabels = { confirmed: 'exchange reported', modeled: 'modeled', simulated: 'simulated', recorded: 'source unavailable' }
const statuses: Record<string, string> = {
  submitted: 'Submitted', partial: 'Partially filled', filled: 'Filled', cancelled: 'Cancelled',
  canceled: 'Cancelled', unknown: 'Awaiting confirmation', failed: 'Failed', rejected: 'Rejected', expired: 'Expired',
}

function OrderTimestamp({ time, primary = false }: { time: OrderTime; primary?: boolean }) {
  const text = wat.format(new Date(time.at))
  return <span>
    <span>{timeLabels[time.source]}</span>{' · '}
    <time dateTime={time.at} className="tabular-nums">{text} WAT</time>
    {primary && !executionSources.has(time.source) && <span className="block">Execution date and time unavailable</span>}
  </span>
}

export function OrderHistory({ orders, live }: { orders: Order[]; live: boolean }) {
  return <section className="rounded-xl border border-border bg-panel p-5 sm:p-6" aria-labelledby="order-history">
    <h2 id="order-history" className="mb-3 text-2xl font-semibold">Order history</h2>
    {orders.length ? <div className="divide-y divide-border">
      {orders.map(order => {
        const execution = order.average_price != null
        return <details key={order.id} className="group min-w-0 py-3">
          <summary className="list-none cursor-pointer rounded-sm focus-visible:outline-2 focus-visible:outline-accent [&::-webkit-details-marker]:hidden">
            <span className="grid min-w-0 gap-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
              <span className="min-w-0">
                <span className="block font-semibold">
                  <span aria-hidden="true" className="mr-1 inline-block text-accent group-open:rotate-90">▸</span>
                  <span className="capitalize">{order.side}</span>
                  {' · '}{order.position == null ? 'Position unavailable' : `Position ${order.position}`}
                </span>
                <span className="block text-xs text-text/75">{statuses[order.status] ?? order.status}</span>
                <span className="block tabular-nums">{execution ? order.filled_qty : order.qty} BTC {execution ? 'filled' : 'ordered'}</span>
              </span>
              <span className="min-w-0 break-words">
                <span className="block font-medium tabular-nums">{format(order.average_price ?? order.limit)}/BTC</span>
                <span className="block text-xs text-text/75">{execution
                  ? order.average_source === 'wallet' ? 'Average from reconciled fills' : 'Average execution price'
                  : 'Limit price'}</span>
                <span className="block text-xs tabular-nums">Trade value {format(order.trade_value ?? null)}</span>
              </span>
              <span className="min-w-0 break-words text-xs text-text/75">
                {order.history_time ? <OrderTimestamp time={order.history_time} primary /> : <span className="block">Execution date and time unavailable</span>}
                {order.fees?.map(fee => <span key={fee.currency + fee.source} className="block tabular-nums">
                  Fee {fee.amount} {fee.currency} · {feeLabels[fee.source]}
                </span>)}
                {order.realized_pnl != null && <span className="block font-medium text-text">
                  {live ? 'Realized P&L' : 'Simulated realized P&L'} {format(order.realized_pnl)}
                  {order.realized_modeled ? ' · modeled fees' : ''}
                </span>}
              </span>
            </span>
          </summary>
          <div className="mt-3 grid gap-1 rounded-md bg-background/40 p-3 text-xs text-text/75">
            <p className="break-all">{live ? 'Exchange order ID' : 'Simulation order ID'} · {order.exchange_id ?? 'Unavailable'}</p>
            <p>Ordered {order.qty} BTC · Remaining {order.remaining} BTC · Limit {format(order.limit)}/BTC</p>
            {order.history_times?.filter(time => time.source !== order.history_time?.source).map(time =>
              <p key={time.source}><OrderTimestamp time={time} /></p>)}
            {order.side === 'sell' && execution && order.realized_pnl == null &&
              <p>Order-level realized P&L unavailable</p>}
          </div>
        </details>
      })}
    </div> : <p>{live ? 'No live orders yet.' : 'No paper orders yet.'}</p>}
  </section>
}
