import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { Cart, GroupState } from './types'

/** Runs `check` every 5 seconds while the tab can be seen, and at once when it comes back. */
export function useVisiblePoll(check: () => void, on: boolean) {
  useEffect(() => {
    if (!on) return
    const tick = () => {
      if (!document.hidden) check()
    }
    const timer = setInterval(tick, 5000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [check, on])
}

/** The host's side of a shared cart. */
export function useGroup(cart: Cart | null, refreshCart: () => Promise<void>) {
  const [state, setState] = useState<GroupState | null>(null)
  // The server says the token once, so after a reload the link can't be shown again.
  const [made, setMade] = useState<{ token: string; expires_at: string } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const picks = useRef('[]')

  const load = useCallback(async () => {
    try {
      const next = await api.group()
      setState(next)
      // A friend added something, so the bill has changed.
      const now = JSON.stringify(next.picks)
      if (now !== picks.current) {
        picks.current = now
        await refreshCart()
      }
    } catch {
      // the next check will try again
    }
  }, [refreshCart])

  // Emptying the cart or ordering ends the link, so look again whenever the cart changes.
  useEffect(() => {
    if (cart) void load()
  }, [cart, load])
  useVisiblePoll(load, state?.status === 'open')

  const run = async (change: () => Promise<void>) => {
    setBusy(true)
    setError('')
    try {
      await change()
    } catch (e) {
      setError((e as Error).message)
    }
    await load()
    setBusy(false)
  }

  const open = state?.status === 'open'
  return {
    state,
    error,
    busy,
    url: open && made?.expires_at === state.expires_at ? `${location.origin}/#/g/${made.token}` : '',
    share: () => run(async () => setMade(await api.shareGroup())),
    stop: () => run(() => api.stopGroup()),
  }
}

export type Group = ReturnType<typeof useGroup>
