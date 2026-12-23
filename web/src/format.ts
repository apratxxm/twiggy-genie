/** The seven the dataset tracks (twiggy/rules.py TRACKED; a test keeps them the same). */
export const TRACKED_ALLERGENS = ['peanut', 'tree_nut', 'dairy', 'egg', 'gluten', 'shellfish', 'soy']
/** rules.py also checks fish, by dish and restaurant name. */
export const CHECKABLE = new Set([...TRACKED_ALLERGENS, 'fish'])

export const CITIES = ['Bengaluru', 'Chennai', 'Delhi', 'Hyderabad', 'Mumbai', 'Pune']

export const DIETS = [
  { value: 'veg', label: 'Vegetarian' },
  { value: 'jain', label: 'Jain' },
  { value: 'eggetarian', label: 'Eggetarian' },
  { value: 'nonveg', label: 'Non-vegetarian' },
]

const amount = new Intl.NumberFormat('en-IN')
export const rupees = (value: number) => `₹${amount.format(value)}`

export const allergenName = (value: string) => value.replace(/_/g, ' ')

export function list(names: string[]): string {
  if (names.length < 2) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

export function avoidingLine(avoiding: string[]): { checked: string; unchecked: string } {
  const checked = avoiding.filter((a) => CHECKABLE.has(a)).map((a) => `no ${allergenName(a)}`)
  const unchecked = avoiding.filter((a) => !CHECKABLE.has(a)).map(allergenName)
  const text = checked.join(', ')
  return { checked: text && text[0].toUpperCase() + text.slice(1), unchecked: list(unchecked) }
}

/** On the order card, so that an allergy Genie missed shows before the yes. */
export const cardAvoiding = (avoiding: string[]) =>
  avoidingLine(avoiding).checked || (avoiding.length ? 'Not avoiding any food we can check' : 'Not avoiding any food')

/** Cart warnings arrive as "CODE: message". */
export const plainWarning = (warning: string) => warning.replace(/^[A-Z_]+: /, '')

export function reasonText(reason: string, avoiding: string[]): string {
  if (reason === 'ABOVE_2000') return 'The total is above ₹2,000.'
  if (reason === 'ABOVE_BUDGET') return 'The total is above your budget.'
  if (reason === 'UNVERIFIED_ALLERGEN') {
    const { unchecked } = avoidingLine(avoiding)
    return `We can't check these dishes for ${unchecked || 'one of your allergies'}.`
  }
  return reason
}

export const STATUS_STEPS = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED']

export const statusLabel = (status: string) =>
  ({
    PLACED: 'Placed',
    ACCEPTED: 'Accepted',
    PREPARING: 'Preparing',
    OUT_FOR_DELIVERY: 'Out for delivery',
    DELIVERED: 'Delivered',
    CANCELLED: 'Cancelled',
  })[status] ?? status

export const isFinished = (status: string) => status === 'DELIVERED' || status === 'CANCELLED'
export const canCancel = (status: string) => status === 'PLACED' || status === 'ACCEPTED'

export const clock = (date: Date) => date.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })

/** `total` comes only with a new order. Tracking and cancelling say where the order is. */
export const orderLine = (order: { status: string; total?: number | null }) =>
  order.total != null ? 'Order placed.' : `Order status: ${statusLabel(order.status).toLowerCase()}.`
