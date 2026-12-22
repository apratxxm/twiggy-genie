import { useEffect, useState } from 'react'
import { api } from './api'
import { isFinished } from './format'
import type { OrderEvent } from './types'

/** Live status of one order. The stream is closed once it is delivered or cancelled. */
export function useTracking(initial: OrderEvent | null) {
  const orderId = initial?.order_id
  const [live, setLive] = useState<OrderEvent | null>(null)

  useEffect(() => {
    if (!orderId) return
    const source = new EventSource(`/api/orders/${encodeURIComponent(orderId)}/events`)
    source.addEventListener('order', (event) => {
      const data: OrderEvent = JSON.parse((event as MessageEvent<string>).data)
      setLive(data)
      if (isFinished(data.status)) source.close()
    })
    source.onerror = () => {
      // The browser reconnects by itself unless the server refused. Then ask once.
      if (source.readyState === EventSource.CLOSED) api.order(orderId).then(setLive, () => {})
    }
    return () => source.close()
  }, [orderId])

  const current = live && live.order_id === orderId ? live : initial
  return { order: current, update: setLive }
}
