import { list, orderLine, cardAvoiding, reasonText, rupees } from '../format'
import { Markdown } from '../markdown'
import type { ChatMessage, Confirm, ToolCall } from '../types'

const TOOL_NAMES: Record<string, string> = {
  search_restaurants: 'Search',
  get_menu: 'Menu',
  add_to_cart: 'Add to cart',
  update_cart_item: 'Change cart',
  view_cart: 'Cart',
  preview_order: 'Check order',
  place_order: 'Place order',
  track_order: 'Track order',
  cancel_order: 'Cancel order',
}

function Tool({ tool }: { tool: ToolCall }) {
  const running = tool.ok === undefined
  return (
    <details className="tool">
      <summary>
        <span className={tool.ok === false ? 'bad' : 'strong'}>{TOOL_NAMES[tool.name] ?? tool.name}</span>{' '}
        <span className="tool-summary">{running ? 'working…' : tool.summary}</span>
      </summary>
      <dl>
        <dt>Tool</dt>
        <dd>
          <code>{tool.name}</code>
        </dd>
        <dt>Arguments</dt>
        <dd>
          <pre tabIndex={0}>{JSON.stringify(tool.arguments ?? {}, null, 2)}</pre>
        </dd>
        {!running && (
          <>
            <dt>Result</dt>
            <dd>
              {tool.summary}
              {tool.error_code && <code> ({tool.error_code})</code>}
            </dd>
          </>
        )}
      </dl>
    </details>
  )
}

export interface CardActions {
  locked: boolean
  stale: boolean
  avoiding: string[]
  answer: (yes: boolean) => void
}

function Card({ confirm, actions }: { confirm: Confirm; actions: CardActions | null }) {
  if (!actions) return <p className="quiet">{confirm.question}</p>
  const { preview } = confirm
  const yes = confirm.kind === 'order' ? 'Yes, place order' : confirm.kind === 'second' ? 'Yes, order anyway' : 'Yes, continue'
  return (
    <section className={`card ${confirm.kind === 'order' ? '' : 'card-warn'}`} aria-label="Confirm your order">
      <h2>{confirm.question}</h2>
      {confirm.kind === 'price_cap' && confirm.cap != null && !confirm.question.replace(/,/g, '').includes(String(confirm.cap)) && (
        <p className="warn">
          {rupees(confirm.total)} is above the {rupees(confirm.cap)} you said.
        </p>
      )}
      {confirm.reasons.map((reason) => (
        <p key={reason} className="warn">
          {reasonText(reason, preview?.avoiding ?? actions.avoiding)}
        </p>
      ))}
      {preview && (
        <>
          <p>{list(preview.items.map((i) => `${i.quantity} × ${i.name}`))}</p>
          <p className="quiet">To {preview.address}</p>
          {cardAvoiding(preview.avoiding) && <p>{cardAvoiding(preview.avoiding)}</p>}
        </>
      )}
      <p className="total">
        <span>Total</span>
        <span className="amount">{rupees(confirm.total)}</span>
      </p>
      {actions.stale && (
        <p className="warn" role="status">
          Your cart changed, so this card is out of date. Genie will check again and ask before ordering.
        </p>
      )}
      <div className="row">
        <button type="button" className="button primary" disabled={actions.locked} onClick={() => actions.answer(true)}>
          {actions.stale ? 'Yes, check again' : yes}
        </button>
        <button type="button" className="button" disabled={actions.locked} onClick={() => actions.answer(false)}>
          No
        </button>
      </div>
    </section>
  )
}

export function Message({ message, card, streaming }: { message: ChatMessage; card: CardActions | null; streaming: boolean }) {
  if (message.role === 'user')
    return (
      <div className="from-user">
        <span className="visually-hidden">You: </span>
        {message.text}
      </div>
    )
  const { confirm, order, error } = message
  return (
    <div className="from-genie">
      <span className="visually-hidden">Genie: </span>
      {message.tools.length > 0 && (
        <div className="tools">
          {message.tools.map((tool) => (
            <Tool key={tool.id} tool={tool} />
          ))}
        </div>
      )}
      {message.text && message.text.trim() !== confirm?.question && <Markdown text={message.text} />}
      {streaming && !message.text && !confirm && !order && <p className="quiet">Genie is working…</p>}
      {confirm && <Card confirm={confirm} actions={card} />}
      {order && (
        <p className={order.total != null ? 'placed' : 'quiet'}>
          {orderLine(order)} <a href="#/orders">See your orders</a>
        </p>
      )}
      {error && (
        <p className={error.code === 'NOTHING_TO_CONFIRM' ? 'warn' : 'bad'} role="alert">
          {error.message}
        </p>
      )}
    </div>
  )
}
