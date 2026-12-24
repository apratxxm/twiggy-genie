// Mirrors twiggy/schemas.py and docs/GENIE.md.

export interface Profile {
  email: string | null
  diet: string
  allergens: string[]
  unknown_allergens: string[]
  city: string | null
  address: string | null
  lat: number | null
  lng: number | null
  budget: number | null
}

export interface CartLine {
  dish_id: string
  name: string
  restaurant_name: string
  price: number
  quantity: number
  line_total: number
  blocked_reason: string | null
}

export interface Cart {
  items: CartLine[]
  total: number
  avoiding: string[]
  warnings: string[]
  eta_minutes: number | null
}

export interface Preview extends Cart {
  address: string
  confirmation_id: string
  expires_at: string
  needs_second_confirmation_reasons: string[]
}

export interface Confirm {
  turn: number
  kind: 'order' | 'second' | 'price_cap'
  question: string
  confirmation_id: string
  reasons: string[]
  total: number
  cap: number | null
  preview: Preview | null
}

export interface OrderEvent {
  order_id: string
  status: string
  eta_minutes: number
  total?: number | null
}

export interface OrderSummary {
  order_id: string
  status: string
  eta_minutes: number
  restaurant_name: string
  total: number
  placed_at: string
}

export interface ToolCall {
  id: string
  name: string
  arguments?: unknown
  ok?: boolean
  summary?: string
  error_code?: string | null
}

export interface TurnError {
  code: string
  message: string
}

export interface ChatMessage {
  turn: number
  role: 'user' | 'assistant'
  text: string
  tools: ToolCall[]
  confirm: Confirm | null
  order: OrderEvent | null
  error?: TurnError
}

export interface ConversationView {
  conversation_id: string
  turn: number
  busy: boolean
  pending: Confirm | null
  messages: ChatMessage[]
}

export type ChatEvent =
  | { type: 'start'; data: { conversation_id: string; turn: number } }
  | { type: 'text'; data: { delta: string } }
  | { type: 'tool_start'; data: ToolCall }
  | { type: 'tool_end'; data: ToolCall }
  | { type: 'cart'; data: Cart }
  | { type: 'confirm'; data: Confirm }
  | { type: 'order'; data: OrderEvent }
  | { type: 'error'; data: TurnError }
  | { type: 'done'; data: Record<string, unknown> }

export interface ChatRequest {
  conversation_id?: string
  seen_turn?: number
  message?: string
  answer?: { confirmation_id: string; yes: boolean }
}

export interface GroupState {
  status: 'none' | 'open' | 'expired'
  expires_at: string | null
  picks: { dish_id: string; guest_name: string; quantity: number }[]
}

/** All a friend with a link is told. */
export interface GuestMenu {
  restaurant_name: string
  dishes: { dish_id: string; name: string; price: number; veg_type: string; allergens: string[] }[]
  picks: { guest_name: string; dish_name: string; quantity: number }[]
}

export type Weather = 'rain' | 'hot' | 'cold' | null
