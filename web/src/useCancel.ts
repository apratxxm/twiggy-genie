import { useState } from 'react'
import { api } from './api'
import type { OrderEvent } from './types'

export function useCancel(orderId: string, onCancelled: (order: OrderEvent) => void) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function cancel() {
    setBusy(true)
    setError('')
    try {
      onCancelled(await api.cancelOrder(orderId))
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }
  return { busy, error, cancel }
}
