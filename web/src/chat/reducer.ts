import type { Cart, ChatEvent, ChatMessage, ChatRequest, Confirm, ConversationView } from '../types'

export interface ChatState {
  loaded: boolean
  conversationId: string | null
  /** The last chat this page knew, so a lost first message is not mistaken for it. */
  previousId: string | null
  /** The seen_turn we send. Raised only on `done`, or when a GET is rendered. */
  turn: number
  messages: ChatMessage[]
  pending: Confirm | null
  cart: Cart | null
  /** The user changed the cart while this card was up. */
  cartEdited: boolean
  /** idle, a turn is streaming, or we are asking GET what happened. */
  phase: 'idle' | 'streaming' | 'recovering'
  /** Another turn is running on the server. */
  serverBusy: boolean
  /** The turn of the stream in progress, and the card it has sent. */
  liveTurn: number | null
  liveConfirm: Confirm | null
  notice: { tone: 'warn' | 'error'; text: string } | null
}

export const initialState: ChatState = {
  loaded: false,
  conversationId: null,
  previousId: null,
  turn: 0,
  messages: [],
  pending: null,
  cart: null,
  cartEdited: false,
  phase: 'idle',
  serverBusy: false,
  liveTurn: null,
  liveConfirm: null,
  notice: null,
}

export type Action =
  | { type: 'view'; view: ConversationView | null }
  | { type: 'send'; text: string }
  | { type: 'event'; event: ChatEvent }
  | { type: 'refused'; notice: string; busy?: boolean }
  | { type: 'dropped' }
  | { type: 'cart'; cart: Cart }
  | { type: 'cartEdited'; cart: Cart }
  | { type: 'notice'; notice: ChatState['notice'] }
  | { type: 'new' }

const message = (role: 'user' | 'assistant', text: string, turn: number): ChatMessage => ({
  turn,
  role,
  text,
  tools: [],
  confirm: null,
  order: null,
})

/** GET may give a tool as one object, or as its start and end events. Either works. */
function mergeTools(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((m) => {
    const byId = new Map<string, ChatMessage['tools'][number]>()
    for (const tool of m.tools ?? []) byId.set(tool.id, { ...byId.get(tool.id), ...tool })
    return { ...m, tools: [...byId.values()] }
  })
}

/** Changes the reply being streamed, which is always the last message. */
function reply(state: ChatState, change: (m: ChatMessage) => ChatMessage): ChatState {
  const last = state.messages[state.messages.length - 1]
  if (!last || last.role !== 'assistant') return state
  return { ...state, messages: [...state.messages.slice(0, -1), change(last)] }
}

function applyEvent(state: ChatState, { type, data }: ChatEvent): ChatState {
  if (state.phase !== 'streaming') return state
  switch (type) {
    case 'start': {
      const messages = state.messages.map((m, i) =>
        i >= state.messages.length - 2 ? { ...m, turn: data.turn } : m,
      )
      return { ...state, conversationId: data.conversation_id, liveTurn: data.turn, messages }
    }
    case 'text':
      return reply(state, (m) => ({ ...m, text: m.text + data.delta }))
    case 'tool_start':
      return reply(state, (m) => ({ ...m, tools: [...m.tools, data] }))
    case 'tool_end':
      return reply(state, (m) => ({ ...m, tools: m.tools.map((t) => (t.id === data.id ? { ...t, ...data } : t)) }))
    case 'cart':
      return { ...state, cart: data }
    case 'confirm':
      return { ...reply(state, (m) => ({ ...m, confirm: data })), pending: data, liveConfirm: data, cartEdited: false }
    case 'order':
      return { ...reply(state, (m) => ({ ...m, order: data })), pending: null, liveConfirm: null }
    case 'error':
      return reply(state, (m) => ({ ...m, error: data }))
    case 'done':
      // A card still pending is always sent again in the turn, so this turn's card is the whole truth.
      return {
        ...state,
        phase: 'idle',
        turn: state.liveTurn ?? state.turn,
        pending: state.liveConfirm,
        liveTurn: null,
        liveConfirm: null,
      }
    default:
      return state
  }
}

export function chatReducer(state: ChatState, action: Action): ChatState {
  switch (action.type) {
    case 'view': {
      const { view } = action
      if (!view) return { ...initialState, loaded: true, cart: state.cart, previousId: state.previousId }
      return {
        ...state,
        loaded: true,
        conversationId: view.conversation_id,
        turn: view.turn,
        messages: mergeTools(view.messages),
        pending: view.pending,
        serverBusy: view.busy,
        phase: 'idle',
        liveTurn: null,
        liveConfirm: null,
      }
    }
    case 'send':
      return {
        ...state,
        phase: 'streaming',
        notice: null,
        liveTurn: null,
        liveConfirm: null,
        messages: [...state.messages, message('user', action.text, 0), message('assistant', '', 0)],
      }
    case 'event':
      return applyEvent(state, action.event)
    case 'refused':
      return {
        ...state,
        phase: 'idle',
        serverBusy: action.busy ?? false,
        messages: state.messages.slice(0, -2),
        notice: { tone: 'warn', text: action.notice },
      }
    case 'dropped':
      return { ...state, phase: 'recovering', liveTurn: null, liveConfirm: null }
    case 'cart':
      return { ...state, cart: action.cart }
    case 'cartEdited':
      return { ...state, cart: action.cart, cartEdited: state.pending !== null }
    case 'notice':
      return { ...state, notice: action.notice }
    case 'new':
      return { ...initialState, loaded: true, cart: state.cart, previousId: state.conversationId ?? state.previousId }
  }
}

export const isLocked = (state: ChatState): boolean => !state.loaded || state.phase !== 'idle' || state.serverBusy

/** The server will ask again if the cart no longer matches the card, so say so. */
export function isCardStale(state: ChatState): boolean {
  const { pending, cart } = state
  if (!pending || state.phase !== 'idle') return false
  if (state.cartEdited) return true
  if (!cart) return false
  if (cart.total !== pending.total) return true
  if (!pending.preview) return false
  const key = (c: Cart) => c.items.map((i) => `${i.dish_id}:${i.quantity}:${i.price}`).join()
  return key(cart) !== key(pending.preview)
}

export type Outgoing = { message: string } | { yes: boolean }

/** The request body, or null when nothing may be sent now. */
export function chatRequest(state: ChatState, out: Outgoing): ChatRequest | null {
  if (isLocked(state)) return null
  const seen = state.conversationId ? { conversation_id: state.conversationId, seen_turn: state.turn } : {}
  if ('message' in out) {
    const text = out.message.trim()
    return text ? { ...seen, message: text } : null
  }
  if (!state.pending || !state.conversationId) return null
  return { ...seen, answer: { confirmation_id: state.pending.confirmation_id, yes: out.yes } }
}

/** After a broken stream: did the server get what we sent? */
export function wasReceived(view: ConversationView | null, sent: { conversationId: string | null; previousId: string | null; turn: number; text: string }) {
  if (!view) return false
  if (sent.conversationId) return view.turn > sent.turn
  return view.conversation_id !== sent.previousId && view.messages.some((m) => m.role === 'user' && m.text === sent.text)
}
