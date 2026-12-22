import { describe, expect, it } from 'vitest'
import { orderLine } from '../src/format'
import { lastOrder } from '../src/chat/Ticket'
import { chatReducer, chatRequest, initialState, isCardStale, wasReceived, type Action, type ChatState } from '../src/chat/reducer'
import type { Cart, ChatEvent, Confirm, ConversationView } from '../src/types'

const cart = (quantity = 1): Cart => ({
  items: [{ dish_id: 'D1', name: 'Dosa', restaurant_name: 'R', price: 100, quantity, line_total: 100 * quantity, blocked_reason: null }],
  total: 100 * quantity,
  avoiding: [],
  warnings: [],
  eta_minutes: 30,
})
const card = (turn: number, id = 'c1'): Confirm => ({
  turn,
  kind: 'order',
  question: 'Place this order?',
  confirmation_id: id,
  reasons: [],
  total: 100,
  cap: null,
  preview: { ...cart(), address: 'A', confirmation_id: id, expires_at: '', needs_second_confirmation_reasons: [] },
})

const run = (state: ChatState, ...actions: Action[]) => actions.reduce(chatReducer, state)
const event = (e: ChatEvent): Action => ({ type: 'event', event: e })
const start = (turn: number) => event({ type: 'start', data: { conversation_id: 'x', turn } })
const done = event({ type: 'done', data: {} })
const confirm = (c: Confirm) => event({ type: 'confirm', data: c })
const loaded = run(initialState, { type: 'view', view: null }, { type: 'cart', cart: cart() })
const withCard = run(loaded, { type: 'send', text: 'dosa' }, start(1), confirm(card(1)), done)

describe('a turn', () => {
  it('collects text, tools, the card and the turn number', () => {
    const state = run(
      loaded,
      { type: 'send', text: 'dosa' },
      start(1),
      event({ type: 'tool_start', data: { id: 't', name: 'add_to_cart', arguments: { dish_id: 'D1' } } }),
      event({ type: 'tool_end', data: { id: 't', name: 'add_to_cart', ok: true, summary: 'Added.' } }),
      event({ type: 'text', data: { delta: 'Added ' } }),
      event({ type: 'text', data: { delta: 'a dosa.' } }),
      confirm(card(1)),
      done,
    )
    expect(state.messages.map((m) => [m.role, m.turn, m.text])).toEqual([
      ['user', 1, 'dosa'],
      ['assistant', 1, 'Added a dosa.'],
    ])
    expect(state.messages[1].tools).toEqual([
      { id: 't', name: 'add_to_cart', arguments: { dish_id: 'D1' }, ok: true, summary: 'Added.' },
    ])
    expect(state).toMatchObject({ turn: 1, phase: 'idle', conversationId: 'x' })
    expect(state.pending?.confirmation_id).toBe('c1')
  })

  it('drops the card when the turn ends without sending one again', () => {
    const state = run(withCard, { type: 'send', text: 'no' }, start(2), done)
    expect(state.pending).toBeNull()
  })

  it('replaces the card with the one sent again', () => {
    const state = run(withCard, { type: 'send', text: 'yes' }, start(2), confirm(card(2)), done)
    expect(state.pending?.turn).toBe(2)
    expect(state.turn).toBe(2)
  })

  it('records an order only from an order event', () => {
    const state = run(withCard, { type: 'send', text: 'Yes' }, start(2))
    expect(lastOrder(state.messages)).toBeNull()
    const placed = run(state, event({ type: 'order', data: { order_id: 'o', status: 'PLACED', eta_minutes: 30, total: 100 } }), done)
    expect(lastOrder(placed.messages)?.preview?.items[0].name).toBe('Dosa')
    expect(placed.pending).toBeNull()

    const track = (order_id: string) =>
      run(placed, { type: 'send', text: 'track' }, start(3), event({ type: 'order', data: { order_id, status: 'PREPARING', eta_minutes: 30, total: null } }), done)
    expect(lastOrder(track('o').messages)?.preview?.items[0].name).toBe('Dosa')
    expect(lastOrder(track('older').messages)?.preview).toBeNull()
  })

  it('says an order was placed only when it was', () => {
    expect(orderLine({ status: 'PLACED', total: 100 })).toBe('Order placed.')
    expect(orderLine({ status: 'CANCELLED', total: null })).toBe('Order status: cancelled.')
    expect(orderLine({ status: 'OUT_FOR_DELIVERY' })).toBe('Order status: out for delivery.')
  })
})

describe('seen_turn', () => {
  it('is left out for a new chat', () => {
    expect(chatRequest(loaded, { message: ' dosa ' })).toEqual({ message: 'dosa' })
  })

  it('is raised only when done arrives', () => {
    const streaming = run(withCard, { type: 'send', text: 'hmm' }, start(2))
    expect(streaming.turn).toBe(1)
    expect(run(streaming, done).turn).toBe(2)
  })

  it('goes with a typed message and with a button press', () => {
    expect(chatRequest(withCard, { message: 'yes' })).toEqual({ conversation_id: 'x', seen_turn: 1, message: 'yes' })
    expect(chatRequest(withCard, { yes: true })).toEqual({
      conversation_id: 'x',
      seen_turn: 1,
      answer: { confirmation_id: 'c1', yes: true },
    })
  })

  it('sends nothing while a turn runs, so a double click sends once', () => {
    const streaming = run(withCard, { type: 'send', text: 'Yes' })
    expect(chatRequest(streaming, { yes: true })).toBeNull()
    expect(chatRequest(streaming, { message: 'x' })).toBeNull()
  })

  it('stays where it was after a broken stream, and nothing is sent until GET is drawn', () => {
    const broken = run(withCard, { type: 'send', text: 'Yes' }, start(2), confirm(card(2, 'c2')), { type: 'dropped' })
    expect(broken.turn).toBe(1)
    expect(chatRequest(broken, { yes: true })).toBeNull()
    const view: ConversationView = { conversation_id: 'x', turn: 2, busy: false, pending: card(2, 'c2'), messages: [] }
    const after = run(broken, { type: 'view', view })
    expect(chatRequest(after, { yes: true })).toMatchObject({ seen_turn: 2, answer: { confirmation_id: 'c2' } })
  })

  it('sends nothing while another turn runs on the server', () => {
    const view: ConversationView = { conversation_id: 'x', turn: 3, busy: true, pending: null, messages: [] }
    expect(chatRequest(run(initialState, { type: 'view', view }), { message: 'hi' })).toBeNull()
  })

  it('takes back a refused message without raising the turn', () => {
    const state = run(withCard, { type: 'send', text: 'again' }, { type: 'refused', notice: 'Wait.' })
    expect(state.messages).toHaveLength(2)
    expect(state).toMatchObject({ turn: 1, phase: 'idle' })
    expect(state.pending?.confirmation_id).toBe('c1')
  })

  it('knows whether a broken send reached the server', () => {
    const view: ConversationView = { conversation_id: 'x', turn: 1, busy: false, pending: null, messages: [] }
    expect(wasReceived(view, { conversationId: 'x', previousId: null, turn: 1, text: 'a' })).toBe(false)
    expect(wasReceived({ ...view, turn: 2 }, { conversationId: 'x', previousId: null, turn: 1, text: 'a' })).toBe(true)
    expect(wasReceived(view, { conversationId: null, previousId: null, turn: 0, text: 'a' })).toBe(false)
    // The same words in the chat before this one are not this message.
    const said: ConversationView = { ...view, messages: [{ turn: 1, role: 'user', text: 'a', tools: [], confirm: null, order: null }] }
    expect(wasReceived(said, { conversationId: null, previousId: 'x', turn: 0, text: 'a' })).toBe(false)
    expect(wasReceived(said, { conversationId: null, previousId: 'w', turn: 0, text: 'a' })).toBe(true)
    expect(chatReducer({ ...initialState, conversationId: 'x' }, { type: 'new' }).previousId).toBe('x')
  })
})

describe('a stale card', () => {
  it('is fresh while the cart matches it', () => {
    expect(isCardStale(withCard)).toBe(false)
  })

  it('is out of date once the user changes the cart, even back again', () => {
    const changed = run(withCard, { type: 'cartEdited', cart: cart(2) })
    expect(isCardStale(changed)).toBe(true)
    expect(isCardStale(run(changed, { type: 'cartEdited', cart: cart(1) }))).toBe(true)
  })

  it('is noticed after a reload from the cart alone', () => {
    expect(isCardStale({ ...withCard, cart: cart(3) })).toBe(true)
  })

  it('clears when the server sends a new card', () => {
    const state = run(withCard, { type: 'cartEdited', cart: cart(2) }, { type: 'send', text: 'Yes' }, start(2),
      confirm({ ...card(2, 'c2'), total: 200, preview: null }), done)
    expect(isCardStale(state)).toBe(false)
  })

  it('has nothing to mark when no card is pending', () => {
    expect(isCardStale(run(loaded, { type: 'cartEdited', cart: cart(2) }))).toBe(false)
  })
})

describe('a reload', () => {
  it('merges tools given as separate start and end events', () => {
    const view: ConversationView = {
      conversation_id: 'x',
      turn: 1,
      busy: false,
      pending: null,
      messages: [{ turn: 1, role: 'assistant', text: '', confirm: null, order: null,
        tools: [{ id: 't', name: 'view_cart', arguments: {} }, { id: 't', name: 'view_cart', ok: true, summary: 'S' }] }],
    }
    expect(run(initialState, { type: 'view', view }).messages[0].tools).toEqual([
      { id: 't', name: 'view_cart', arguments: {}, ok: true, summary: 'S' },
    ])
  })
})
