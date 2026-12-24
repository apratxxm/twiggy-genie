import { SseParser } from './sse'
import type {
  Cart,
  ChatEvent,
  ChatRequest,
  ConversationView,
  GroupState,
  GuestMenu,
  OrderEvent,
  OrderSummary,
  Profile,
  Weather,
} from './types'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message)
  }
}

let onLoggedOut = () => {}
export function setOnLoggedOut(handler: () => void) {
  onLoggedOut = handler
}

async function toError(response: Response): Promise<ApiError> {
  let code = 'HTTP_ERROR'
  let message = 'Something went wrong. Try again.'
  try {
    const body = await response.json()
    if (typeof body.code === 'string') code = body.code
    if (typeof body.message === 'string') message = body.message
    else if (code === 'INVALID_REQUEST') message = 'Some of that was not accepted. Check the fields and try again.'
  } catch {
    // not JSON
  }
  if (code === 'NOT_LOGGED_IN') onLoggedOut()
  return new ApiError(response.status, code, message)
}

async function request<T>(method: string, path: string, body?: unknown, headers?: Record<string, string>): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? headers : { 'Content-Type': 'application/json', ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'NETWORK', "Can't reach Twiggy. Check your connection and try again.")
  }
  if (!response.ok) throw await toError(response)
  return (response.status === 204 ? undefined : await response.json()) as T
}

const id = encodeURIComponent
// In a header, not the path, so that the link's token stays out of server logs.
const link = (token: string) => ({ 'X-Group-Token': token })

export const api = {
  signup: (email: string, password: string) => request<Profile>('POST', '/api/signup', { email, password }),
  login: (email: string, password: string) => request<Profile>('POST', '/api/login', { email, password }),
  logout: () => request<void>('POST', '/api/logout'),
  profile: () => request<Profile>('GET', '/api/profile'),
  saveProfile: (changes: Partial<Profile>) => request<Profile>('PATCH', '/api/profile', changes),
  newMcpToken: () => request<{ token: string; expires_at: string }>('POST', '/api/mcp-token'),
  revokeMcpToken: () => request<void>('DELETE', '/api/mcp-token'),
  weather: () => request<{ state: Weather }>('GET', '/api/weather'),
  cart: () => request<Cart>('GET', '/api/cart'),
  setQuantity: (dishId: string, quantity: number) => request<Cart>('PUT', `/api/cart/items/${id(dishId)}`, { quantity }),
  forgetAllergens: () => request<Cart>('DELETE', '/api/cart/allergens'),
  group: () => request<GroupState>('GET', '/api/group'),
  shareGroup: () => request<{ token: string; expires_at: string }>('POST', '/api/group'),
  stopGroup: () => request<void>('DELETE', '/api/group'),
  guestMenu: (token: string) => request<GuestMenu>('GET', '/api/group/guest', undefined, link(token)),
  guestAdd: (token: string, name: string, dishId: string) =>
    request<GuestMenu>('POST', '/api/group/guest', { name, dish_id: dishId, quantity: 1 }, link(token)),
  orders: () => request<OrderSummary[]>('GET', '/api/orders'),
  order: (orderId: string) => request<OrderEvent>('GET', `/api/orders/${id(orderId)}`),
  cancelOrder: (orderId: string) => request<OrderEvent>('POST', `/api/orders/${id(orderId)}/cancel`),
  conversation: (conversationId?: string) =>
    request<ConversationView>('GET', conversationId ? `/api/chat/${id(conversationId)}` : '/api/chat'),
}

/**
 * Reads one turn. Resolves true only if `done` arrived, so a dropped stream is
 * never mistaken for a finished one.
 */
export async function readTurn(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: ChatEvent) => void,
): Promise<boolean> {
  const reader = body.getReader()
  const parser = new SseParser()
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) return false
      for (const { event, data } of parser.push(value)) {
        onEvent({ type: event, data: JSON.parse(data) } as ChatEvent)
        if (event === 'done') {
          void reader.cancel().catch(() => {})
          return true
        }
      }
    }
  } catch {
    void reader.cancel().catch(() => {})
    return false
  }
}

/** Throws ApiError if the turn was refused before the stream started. */
export async function postChat(body: ChatRequest, signal: AbortSignal): Promise<ReadableStream<Uint8Array> | null> {
  let response: Response
  try {
    response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    })
  } catch {
    return null // the server may or may not have it: the caller asks with GET
  }
  if (!response.ok) {
    if (response.status >= 500) return null
    throw await toError(response)
  }
  return response.body
}
