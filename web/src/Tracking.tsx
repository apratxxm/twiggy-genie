import { canCancel, STATUS_STEPS, statusLabel } from './format'
import type { OrderEvent } from './types'
import { useCancel } from './useCancel'

/** The status steps and the cancel button, under a placed order's ticket. */
export function Tracking({ order, onChange }: { order: OrderEvent; onChange: (order: OrderEvent) => void }) {
  const { busy, error, cancel } = useCancel(order.order_id, onChange)
  const at = STATUS_STEPS.indexOf(order.status)
  return (
    <div className="tracking">
      {order.status === 'CANCELLED' ? (
        <p className="bad strong" role="status">
          Order cancelled
        </p>
      ) : (
        <>
          <p className="visually-hidden" role="status">
            Order status: {statusLabel(order.status)}
          </p>
          <ol className="steps" aria-label="Order progress">
            {STATUS_STEPS.map((step, i) => (
              <li key={step} className={i === at ? 'now' : i < at ? 'past' : 'next'} aria-current={i === at ? 'step' : undefined}>
                {statusLabel(step)}
              </li>
            ))}
          </ol>
        </>
      )}
      {canCancel(order.status) && (
        <button type="button" className="button" onClick={cancel} disabled={busy}>
          Cancel order
        </button>
      )}
      {error && (
        <p className="bad" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
