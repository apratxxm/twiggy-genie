import { api } from '../api'
import { allergenName, avoidingLine, list, plainWarning, rupees } from '../format'
import { Tracking } from '../Tracking'
import type { Cart, ChatMessage, OrderEvent, Preview, Profile } from '../types'
import type { Group } from '../useGroup'
import { Share } from './Share'
import type { Chat } from './useChat'

export interface Placed {
  order: OrderEvent
  preview: Preview | null
}

/** The newest order in this chat, with the dishes from the card that led to it. */
export function lastOrder(messages: ChatMessage[]): Placed | null {
  let preview: Preview | null = null
  let found: Placed | null = null
  for (const m of messages) {
    if (m.confirm?.preview) preview = m.confirm.preview
    if (m.order) {
      // A new order carries its total and follows its card. Tracking or cancelling keeps the dishes only of the same order.
      const { order_id, total } = m.order
      const last = found as Placed | null
      const dishes = total == null ? (last?.order.order_id === order_id ? last.preview : null) : preview
      found = { order: m.order, preview: dishes && (total == null || total === dishes.total) ? dishes : null }
    }
  }
  return found
}

function Avoiding({ cart, profile, chat }: { cart: Cart; profile: Profile; chat: Chat }) {
  const { checked, unchecked } = avoidingLine(cart.avoiding)
  const fromProfile = new Set([...profile.allergens, ...profile.unknown_allergens])
  const fromChat = cart.avoiding.filter((a) => !fromProfile.has(a))
  if (!cart.avoiding.length) return null
  return (
    <div className="ticket-avoiding">
      {checked && <p className="strong">{checked}</p>}
      {unchecked && <p className="warn">Can't check for {unchecked}. Ordering will ask you twice.</p>}
      {fromChat.length > 0 && (
        <button
          type="button"
          className="link"
          disabled={chat.state.phase !== 'idle' || chat.state.serverBusy}
          onClick={() => chat.editCart(api.forgetAllergens)}
        >
          Stop avoiding {list(fromChat.map(allergenName))} (said in chat)
        </button>
      )}
    </div>
  )
}

interface Props {
  chat: Chat
  profile: Profile
  placed: Placed | null
  order: OrderEvent | null
  onOrderChange: (order: OrderEvent) => void
  group: Group
}

/** "Asha added 2, Ravi added 1" for one dish. Nothing once the host has lowered it below that. */
function AddedBy({ group, dishId, inCart }: { group: Group; dishId: string; inCart: number }) {
  const totals = new Map<string, number>()
  for (const pick of group.state?.picks ?? []) {
    if (pick.dish_id === dishId) totals.set(pick.guest_name, (totals.get(pick.guest_name) ?? 0) + pick.quantity)
  }
  if ([...totals.values()].reduce((sum, n) => sum + n, 0) > inCart || !totals.size) return null
  return <span className="quiet added">{[...totals].map(([name, quantity]) => `${name} added ${quantity}`).join(', ')}</span>
}

export function Ticket({ chat, profile, placed, order, onOrderChange, group }: Props) {
  const { cart, phase, serverBusy } = chat.state
  if (!cart) return <div className="ticket" aria-busy="true" />
  const locked = phase !== 'idle' || serverBusy
  const set = (dishId: string, quantity: number) => chat.editCart(() => api.setQuantity(dishId, quantity))

  if (!cart.items.length && placed && order) {
    const total = order.total ?? placed.preview?.total
    return (
      <section className="ticket" aria-label="Your order">
        <h2>{order.status === 'DELIVERED' ? 'Delivered' : order.status === 'CANCELLED' ? 'Cancelled' : 'Your order'}</h2>
        {placed.preview && (
          <>
            <p className="quiet">{placed.preview.items[0]?.restaurant_name}</p>
            <ul className="lines">
              {placed.preview.items.map((line) => (
                <li key={line.dish_id} className="line">
                  <span className="dish">
                    {line.quantity} × {line.name}
                  </span>
                  <span className="amount">{rupees(line.line_total)}</span>
                </li>
              ))}
            </ul>
          </>
        )}
        {total != null && (
          <p className="total">
            <span>Total</span>
            <span className="amount">{rupees(total)}</span>
          </p>
        )}
        {order.status !== 'CANCELLED' && <p>Estimated delivery time: {order.eta_minutes} min</p>}
        <Tracking order={order} onChange={onOrderChange} />
      </section>
    )
  }

  return (
    <section className="ticket" aria-label="Your bill">
      <h2>Your bill</h2>
      {cart.items.length === 0 ? (
        <p className="quiet">Nothing on it yet.</p>
      ) : (
        <>
          <p className="quiet">{cart.items[0].restaurant_name}</p>
          <ul className="lines">
            {cart.items.map((line) => (
              <li key={line.dish_id} className="line settle">
                <span className="dish">{line.name}</span>
                <span className="amount">{rupees(line.line_total)}</span>
                <span className="quantity">
                  <button
                    type="button"
                    className="step"
                    aria-label={`One less ${line.name}`}
                    disabled={locked || line.quantity <= 1}
                    onClick={() => set(line.dish_id, line.quantity - 1)}
                  >
                    −
                  </button>
                  <output aria-label={`Quantity of ${line.name}`}>{line.quantity}</output>
                  <button
                    type="button"
                    className="step"
                    aria-label={`One more ${line.name}`}
                    disabled={locked || line.quantity >= 20}
                    onClick={() => set(line.dish_id, line.quantity + 1)}
                  >
                    +
                  </button>
                </span>
                <button
                  type="button"
                  className="link remove"
                  aria-label={`Remove ${line.name}`}
                  disabled={locked}
                  onClick={() => set(line.dish_id, 0)}
                >
                  Remove
                </button>
                <AddedBy group={group} dishId={line.dish_id} inCart={line.quantity} />
                {line.blocked_reason && (
                  <span className="bad blocked">
                    {line.blocked_reason === 'DIET_BLOCKED' ? 'Not in your diet. Remove it.' : 'Has something you avoid. Remove it.'}
                  </span>
                )}
              </li>
            ))}
          </ul>
          <p className="total">
            <span>Total</span>
            <span className="amount">{rupees(cart.total)}</span>
          </p>
          {cart.eta_minutes != null && <p className="quiet">About {cart.eta_minutes} min to deliver</p>}
        </>
      )}
      <Avoiding cart={cart} profile={profile} chat={chat} />
      {cart.warnings
        .filter((w) => !w.startsWith("Can't check for:") && !/^(ALLERGEN|DIET)_BLOCKED/.test(w))
        .map((warning) => (
          <p key={warning} className="warn">
            {plainWarning(warning)}
          </p>
        ))}
      {cart.items.length > 0 && <Share group={group} />}
      {order && placed && cart.items.length > 0 && !['DELIVERED', 'CANCELLED'].includes(order.status) && (
        <p>
          <a href="#/orders">Your earlier order is on its way</a>
        </p>
      )}
    </section>
  )
}
