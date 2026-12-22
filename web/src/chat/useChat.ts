import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { ApiError, api, postChat, readTurn } from '../api'
import type { ConversationView } from '../types'
import { chatReducer, chatRequest, initialState, wasReceived, type Action, type ChatState, type Outgoing } from './reducer'

const POLL_MS = 2000
const GIVE_UP_AFTER = 75 // polls: a little past the 2 minutes a claim can last

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

async function getView(conversationId: string | null): Promise<ConversationView | null> {
  try {
    return await api.conversation(conversationId ?? undefined)
  } catch (error) {
    if (error instanceof ApiError && error.code === 'CONVERSATION_NOT_FOUND') return null
    throw error
  }
}

export function useChat() {
  const [state, reduce] = useReducer(chatReducer, initialState)
  // The callbacks outlive renders, so they read the newest state from here.
  const ref = useRef<ChatState>(state)
  ref.current = state
  const dispatch = useCallback((action: Action) => {
    ref.current = chatReducer(ref.current, action)
    reduce(action)
  }, [])
  const [restored, setRestored] = useState<{ text: string } | null>(null)
  const [finished, setFinished] = useState(0)
  const aborter = useRef<AbortController | null>(null)
  const alive = useRef(true)

  const refreshCart = useCallback(async () => {
    try {
      dispatch({ type: 'cart', cart: await api.cart() })
    } catch {
      // the next turn or visit will try again
    }
  }, [dispatch])

  /** GET until no turn is running, then draw what it says. Returns false if we couldn't. */
  const poll = useCallback(
    async (conversationId: string | null) => {
      for (let tries = 0; alive.current && tries < GIVE_UP_AFTER; tries++) {
        try {
          const view = await getView(conversationId)
          if (!view?.busy) return { view }
          if (ref.current.phase === 'idle') dispatch({ type: 'view', view })
        } catch {
          // offline for a moment
        }
        await sleep(POLL_MS)
      }
      if (alive.current) dispatch({ type: 'notice', notice: { tone: 'error', text: "Can't reach Twiggy. Reload the page." } })
      return null
    },
    [dispatch],
  )

  const load = useCallback(async () => {
    try {
      const view = await getView(null)
      dispatch({ type: 'view', view })
      if (view?.busy) {
        const settled = await poll(view.conversation_id)
        if (settled) dispatch({ type: 'view', view: settled.view })
      }
    } catch (error) {
      dispatch({ type: 'notice', notice: { tone: 'error', text: (error as Error).message } })
    }
    await refreshCart()
  }, [dispatch, poll, refreshCart])

  useEffect(() => {
    alive.current = true
    void load()
    return () => {
      alive.current = false
      aborter.current?.abort()
    }
  }, [load])

  const send = useCallback(
    async (out: Outgoing) => {
      const before = ref.current
      const body = chatRequest(before, out)
      if (!body) return
      const text = 'message' in out ? body.message! : out.yes ? 'Yes' : 'No'
      const typed = 'message' in out
      dispatch({ type: 'send', text })
      aborter.current = new AbortController()

      try {
        const stream = await postChat(body, aborter.current.signal)
        const finishedCleanly = stream && (await readTurn(stream, (event) => dispatch({ type: 'event', event })))
        if (!alive.current) return
        if (finishedCleanly) {
          setFinished((n) => n + 1)
          await refreshCart()
          return
        }
      } catch (error) {
        const refusal = error as ApiError
        if (typed) setRestored({ text })
        if (refusal.code === 'CONVERSATION_NOT_FOUND') {
          dispatch({ type: 'new' })
          dispatch({ type: 'notice', notice: { tone: 'warn', text: 'That chat is gone. Send it again to start a new one.' } })
          return
        }
        const busy = refusal.status === 409
        dispatch({
          type: 'refused',
          busy,
          notice: busy ? 'Another message is still being answered. Wait a moment, then send again.' : refusal.message,
        })
        if (busy) {
          const settled = await poll(before.conversationId)
          if (settled) dispatch({ type: 'view', view: settled.view })
          await refreshCart()
        }
        return
      }

      // The stream broke. Only GET knows what happened, and nothing is sent until it answers.
      const conversationId = ref.current.conversationId
      dispatch({ type: 'dropped' })
      const settled = await poll(conversationId)
      if (!settled) return
      const sent = { conversationId: before.conversationId, turn: before.turn, text }
      if (wasReceived(settled.view, { ...sent, conversationId })) {
        dispatch({ type: 'view', view: settled.view })
      } else {
        // A new chat that never arrived must not show the previous one.
        dispatch({ type: 'view', view: before.conversationId ? settled.view : null })
        if (typed) setRestored({ text })
        dispatch({ type: 'notice', notice: { tone: 'warn', text: "That didn't go through. Check your connection and try again." } })
      }
      await refreshCart()
    },
    [dispatch, poll, refreshCart],
  )

  const editCart = useCallback(
    async (change: () => Promise<NonNullable<ChatState['cart']>>) => {
      try {
        dispatch({ type: 'notice', notice: null })
        dispatch({ type: 'cartEdited', cart: await change() })
      } catch (error) {
        dispatch({ type: 'notice', notice: { tone: 'error', text: (error as Error).message } })
        await refreshCart()
      }
    },
    [dispatch, refreshCart],
  )

  const startNew = useCallback(() => dispatch({ type: 'new' }), [dispatch])

  return { state, send, editCart, startNew, refreshCart, restored, finished }
}

export type Chat = ReturnType<typeof useChat>
