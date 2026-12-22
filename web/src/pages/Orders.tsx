import { useEffect, useState } from 'react'
import { api } from '../api'
import { clock, isFinished, rupees, statusLabel } from '../format'
import { Tracking } from '../Tracking'
import type { OrderSummary } from '../types'
import { useTracking } from '../useTracking'

const day = (date: Date) => date.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

function Order({ order }: { order: OrderSummary }) {
  const tracking = useTracking(isFinished(order.status) ? null : order)
  const status = tracking.order?.status ?? order.status
  const placed = new Date(order.placed_at)
  return (
    <li className={isFinished(status) ? 'order' : 'ticket'}>
      <h2 className="order-head">
        <span>{order.restaurant_name}</span>
        <span className="amount">{rupees(order.total)}</span>
      </h2>
      <p className="quiet">
        {day(placed)}, {clock(placed)}
        {isFinished(status) && (
          <>
            {' · '}
            <span className={status === 'CANCELLED' ? 'bad' : 'good'}>{statusLabel(status)}</span>
          </>
        )}
      </p>
      {!isFinished(status) && (
        <p>Expected around {clock(new Date(placed.getTime() + order.eta_minutes * 60_000))}</p>
      )}
      {tracking.order && !isFinished(status) && <Tracking order={tracking.order} onChange={tracking.update} />}
    </li>
  )
}

export function Orders() {
  const [orders, setOrders] = useState<OrderSummary[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    api.orders().then(setOrders, (e: Error) => setError(e.message))
  }, [])

  return (
    <main className="narrow">
      <h1>Orders</h1>
      {error && (
        <p className="bad" role="alert">
          {error}
        </p>
      )}
      {!orders && !error && <p className="quiet">Loading…</p>}
      {orders?.length === 0 && (
        <p>
          No orders yet. <a href="#/">Ask Genie for something</a>
        </p>
      )}
      <ul className="orders">
        {orders?.map((order) => (
          <Order key={order.order_id} order={order} />
        ))}
      </ul>
    </main>
  )
}
