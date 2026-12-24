// A stand-in for the backend: the REST and SSE contract of docs/GENIE.md with canned turns.
//   node mock/server.mjs                 API on :8787, for `npm run dev`
//   node mock/server.mjs --static dist   also serves the build, under the production CSP
//
// What you type picks the scenario:
//   "something nice"      clarifying question     "... under 50"    price cap card
//   "prawn curry"         refusal + alternative   "... for office"  above 2000, second yes
//   "... closed ..."      tool error              "llm down" / "tools down"
//   "slow ..."            slow turn               "drop ..."        stream breaks mid-turn
//   "too many ..."        429
import { randomBytes } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { extname, join, resolve, sep } from 'node:path'

const port = Number(process.env.PORT || 8787)
const speed = Number(process.env.MOCK_DELAY_MS ?? 120)
const thresholds = (process.env.ORDER_STATUS_SECONDS || '20,60,150,270').split(',').map(Number)
const staticAt = process.argv.indexOf('--static')
const staticDir = staticAt > 0 ? resolve(process.argv[staticAt + 1]) : null

export const CSP =
  "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; font-src 'self'"

const data = (name) => JSON.parse(readFileSync(new URL(`../../data/${name}.json`, import.meta.url), 'utf8'))
const restaurants = new Map(data('restaurants').map((r) => [r.id, r]))
const dishes = new Map(data('dishes').map((d) => [d.id, d]))

const users = new Map() // by email
const sessions = new Map() // cookie -> user
const shares = new Map() // link token -> shared cart
const sleep = (ms) => new Promise((done) => setTimeout(done, ms))
const id = () => randomBytes(8).toString('hex')

class Refusal extends Error {
  constructor(status, code, message) {
    super(message)
    Object.assign(this, { status, code })
  }
}

const TRACKED = ['peanut', 'tree_nut', 'dairy', 'egg', 'gluten', 'shellfish', 'soy', 'fish']
const profileOf = (u) => ({
  email: u.email, diet: u.diet, allergens: u.allergens, unknown_allergens: u.unknown,
  city: u.city, address: u.address, lat: null, lng: null, budget: u.budget,
})
const avoiding = (u) => [...new Set([...u.allergens, ...u.unknown, ...u.chatAllergens])].sort()

const fits = (u, d) =>
  !d.allergens.some((a) => avoiding(u).includes(a)) &&
  (u.diet === 'nonveg' || (u.diet === 'eggetarian' ? d.veg_type !== 'nonveg' : d.veg_type === 'veg')) &&
  (u.diet !== 'jain' || d.jain_friendly)

function findDish(u, test = () => true) {
  return [...dishes.values()].find((d) => {
    const r = restaurants.get(d.restaurant_id)
    return r.city === u.city && r.is_open && fits(u, d) && test(d)
  })
}

function cartOf(u) {
  const items = u.cart.map(({ dish_id, quantity }) => {
    const d = dishes.get(dish_id)
    return {
      dish_id, name: d.name, restaurant_name: restaurants.get(d.restaurant_id).name,
      price: d.price, quantity, line_total: d.price * quantity, blocked_reason: fits(u, d) ? null : 'ALLERGEN_BLOCKED',
    }
  })
  const unknown = avoiding(u).filter((a) => !TRACKED.includes(a))
  return {
    items,
    total: items.reduce((sum, i) => sum + i.line_total, 0),
    avoiding: avoiding(u),
    warnings: items.length && unknown.length
      ? [`Can't check for: ${unknown.join(', ')}. Dishes are not filtered for this; ordering needs a second confirmation.`]
      : [],
    eta_minutes: items.length ? 34 : null,
  }
}

function setCart(u, items) {
  u.cart = items
  u.version++
}

function reasonsFor(u, total) {
  const reasons = []
  if (total > 2000) reasons.push('ABOVE_2000')
  if (u.budget !== null && total > u.budget) reasons.push('ABOVE_BUDGET')
  if (avoiding(u).some((a) => !TRACKED.includes(a))) reasons.push('UNVERIFIED_ALLERGEN')
  return reasons
}

function card(u, kind, cap = null) {
  const cart = cartOf(u)
  const confirmation_id = id()
  const reasons = reasonsFor(u, cart.total)
  const preview = {
    ...cart, address: u.address, confirmation_id,
    expires_at: new Date(Date.now() + 600_000).toISOString(), needs_second_confirmation_reasons: reasons,
  }
  return {
    kind, confirmation_id, total: cart.total, cap,
    reasons: kind === 'second' ? reasons : [],
    question: kind === 'price_cap' ? `This is ₹${cart.total}, above your ₹${cap}. Continue?`
      : kind === 'second' ? 'Please confirm once more. Place this order?' : 'Place this order?',
    preview: kind === 'second' ? null : preview,
    version: u.version,
  }
}

const statusOf = (order) => {
  if (order.cancelled) return 'CANCELLED'
  const age = (Date.now() - order.placedAt) / 1000
  return ['ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'].reduce(
    (status, name, i) => (age >= thresholds[i] ? name : status), 'PLACED')
}
const orderOut = (o) => ({ order_id: o.id, status: statusOf(o), eta_minutes: 34 })
const findOrder = (u, orderId) => {
  const order = u.orders.find((o) => o.id === orderId)
  if (!order) throw new Refusal(404, 'ORDER_NOT_FOUND', 'You have no order with that id.')
  return order
}

function place(u) {
  const cart = cartOf(u)
  const order = {
    id: id(), placedAt: Date.now(), cancelled: false, total: cart.total,
    restaurant_name: cart.items[0].restaurant_name,
  }
  u.orders.unshift(order)
  u.chatAllergens = []
  setCart(u, [])
  return { ...orderOut(order), total: order.total }
}

// ---- chat ----

async function turn(u, conversation, body, send) {
  const answerId = body.answer?.confirmation_id
  const text = body.message ?? (body.answer.yes ? 'Yes' : 'No')
  const said = text.toLowerCase()
  const n = ++conversation.turn
  const reply = { turn: n, role: 'assistant', text: '', tools: [], confirm: null, order: null }
  conversation.messages.push({ turn: n, role: 'user', text, tools: [], confirm: null, order: null }, reply)
  const pause = () => sleep(said.startsWith('slow') ? speed * 25 : speed)

  send('start', { conversation_id: conversation.id, turn: n })

  const say = async (words) => {
    for (const delta of words.match(/\S+\s*/g)) {
      reply.text += delta
      send('text', { delta })
      await sleep(speed / 6)
    }
  }
  const tool = async (name, args, run) => {
    const call = { id: id(), name, arguments: args }
    reply.tools.push(call)
    send('tool_start', { id: call.id, name, arguments: args })
    await pause()
    const [ok, summary, error_code = null] = run()
    Object.assign(call, { ok, summary, error_code })
    send('tool_end', { id: call.id, name, ok, summary, error_code })
  }
  const confirm = (pending) => {
    conversation.pending = { ...pending, turn: n }
    const { version, ...event } = conversation.pending
    reply.confirm = event
    send('confirm', event)
  }
  const ordered = () => {
    reply.order = place(u)
    send('cart', cartOf(u))
    send('order', reply.order)
    conversation.pending = null
  }
  const fail = (code, message) => send('error', { code, message })
  const add = async (dish, quantity = 1) => {
    await tool('add_to_cart', { dish_id: dish.id, quantity }, () => {
      const same = u.cart[0] && dishes.get(u.cart[0].dish_id).restaurant_id === dish.restaurant_id
      setCart(u, [...(same ? u.cart.filter((i) => i.dish_id !== dish.id) : []), { dish_id: dish.id, quantity }])
      return [true, `Added ${quantity} × ${dish.name} from ${restaurants.get(dish.restaurant_id).name}.`]
    })
    send('cart', cartOf(u))
  }
  const preview = async (kind = 'order', cap = null) => {
    await tool('preview_order', {}, () => [true, `Total ₹${cartOf(u).total.toLocaleString('en-IN')}, delivering to your address.`])
    send('cart', cartOf(u))
    confirm(card(u, kind, cap))
  }

  const pending = conversation.pending
  const yes = body.answer ? body.answer.yes : /^(yes|haan|haanji|ha|ok|okay|confirm)\W*$/.test(said)
  const no = body.answer ? !body.answer.yes : /^(no|nahi|cancel|mat karo)\W*$/.test(said)

  if (yes) {
    if (!pending || body.seen_turn !== pending.turn || (answerId && answerId !== pending.confirmation_id)) {
      fail('NOTHING_TO_CONFIRM', 'There was nothing new to confirm. Look at the card and answer again.')
      if (pending) confirm(pending)
    } else if (!u.cart.length) {
      conversation.pending = null
      await say('Your cart is empty, so there is nothing to order.')
    } else if (pending.version !== u.version) {
      await say('Your cart changed, so I checked it again. Nothing is ordered yet.')
      await preview()
    } else if (pending.kind === 'price_cap') {
      await preview()
    } else if (pending.kind === 'order' && reasonsFor(u, pending.total).length) {
      await tool('place_order', { confirmation_id: pending.confirmation_id }, () => [true, 'Needs a second yes.'])
      confirm(card(u, 'second'))
    } else {
      await tool('place_order', { confirmation_id: pending.confirmation_id }, () => [true, 'Order placed.'])
      ordered()
    }
    return
  }
  conversation.pending = null
  if (no && pending) return say('Not ordered. Your cart is still here.')

  if (/no peanut/.test(said) && !u.chatAllergens.includes('peanut')) u.chatAllergens.push('peanut')

  if (said.includes('llm down')) {
    await say('Let me look. ')
    fail('LLM_UNAVAILABLE', "Genie's language model isn't answering right now. Your cart is safe. Try again in a minute.")
  } else if (said.includes('tools down')) {
    fail('TOOLS_UNAVAILABLE', "Genie can't reach the kitchen system right now. Try again in a minute.")
  } else if (/something nice|^food$|surprise/.test(said)) {
    await say('Happy to. What are you in the mood for: something light, something spicy, or a full meal? A budget helps too.')
  } else if (said.includes('prawn')) {
    await tool('search_restaurants', { query: 'prawn' }, () => [true, 'No dish matches that is safe for you.'])
    const other = findDish(u, (d) => /chicken|paneer|dal/i.test(d.name)) ?? findDish(u)
    await tool('add_to_cart', { dish_id: 'D0000' }, () => [false, 'Prawn curry has shellfish, which you avoid.', 'ALLERGEN_BLOCKED'])
    await say(`I can't add a prawn curry: it has **shellfish**, which you avoid. I put ${other.name} in the cart instead.`)
    await add(other)
    await preview()
  } else if (said.includes('closed')) {
    await tool('add_to_cart', { dish_id: 'D0000', quantity: 1 }, () => [
      false, "That restaurant is closed and can't take orders.", 'RESTAURANT_CLOSED'])
    await say('That place is closed right now. Tell me a dish and I will find it somewhere open.')
  } else {
    const hindi = /kuch|khilao|chahiye|mangwa|khana|[\u0900-\u097F]/.test(said)
    const cap = Number(/(?:under|below)\s*₹?\s*(\d+)/.exec(said)?.[1] ?? 0)
    const many = /office|\b10\b/.test(said)
    const dish = (many ? findDish(u, (d) => d.price >= 250) : findDish(u, (d) => !cap || d.price <= cap)) ?? findDish(u)
    await tool('search_restaurants', { query: said.slice(0, 40), avoid_allergens: avoiding(u), limit: 10 }, () => [
      true, `Found places in ${u.city}.`])
    if (!dish) return say('Nothing safe matched that. Try another dish.')
    if (said.startsWith('drop')) {
      send('drop')
      await sleep(speed * 10)
    }
    await say(hindi
      ? `Yeh raha: ${dish.name}, ${restaurants.get(dish.restaurant_id).name} se. Cart mein daal diya hai.`
      : `I picked ${dish.name} from ${restaurants.get(dish.restaurant_id).name}. It is well rated and can reach you in about 34 minutes.`)
    await add(dish, many ? 10 : 1)
    if (cap && cartOf(u).total > cap) await preview('price_cap', cap)
    else await preview()
  }
}

async function chat(u, body, res) {
  const message = body.message
  if ((message === undefined) === (body.answer === undefined)) throw new Refusal(422, 'INVALID_REQUEST', 'Send one.')
  if (message !== undefined && (!message || message.length > 1000)) throw new Refusal(422, 'INVALID_REQUEST', 'Bad message.')
  let conversation = u.conversations.find((c) => c.id === body.conversation_id)
  if (body.conversation_id && !conversation) throw new Refusal(404, 'CONVERSATION_NOT_FOUND', 'No such chat.')
  if (body.conversation_id && !Number.isInteger(body.seen_turn)) throw new Refusal(422, 'INVALID_REQUEST', 'seen_turn')
  if (message?.toLowerCase().startsWith('too many'))
    throw new Refusal(429, 'RATE_LIMITED', "You've reached today's limit of 60 messages. Try again tomorrow.")
  if (conversation?.busy) throw new Refusal(409, 'CONVERSATION_BUSY', 'Another turn is running.')
  if (!conversation) {
    conversation = { id: id(), turn: 0, busy: false, pending: null, messages: [] }
    u.conversations.push(conversation)
  }
  conversation.busy = true
  res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
  const send = (event, payload) => {
    if (event === 'drop') return res.destroy()
    if (!res.destroyed) res.write(`event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`)
  }
  try {
    await turn(u, conversation, body, send)
  } finally {
    conversation.busy = false
    send('done', { tool_calls: 0, llm_calls: 0, input_tokens: 0, output_tokens: 0, model: null, latency_ms: 0 })
    if (!res.destroyed) res.end()
  }
}

function view(conversation) {
  if (!conversation) throw new Refusal(404, 'CONVERSATION_NOT_FOUND', 'No such chat.')
  let pending = null
  if (conversation.pending) {
    const { version, ...rest } = conversation.pending
    pending = rest
  }
  const { id: conversation_id, turn, busy, messages } = conversation
  return { conversation_id, turn, busy, pending, messages }
}

// ---- routes ----

async function readBody(req) {
  let text = ''
  for await (const chunk of req) text += chunk
  try {
    return text ? JSON.parse(text) : {}
  } catch {
    throw new Refusal(422, 'INVALID_REQUEST', 'Bad JSON.')
  }
}

function send(res, status, body, headers = {}) {
  res.writeHead(status, { 'Content-Type': 'application/json', ...headers })
  res.end(body === undefined ? undefined : JSON.stringify(body))
}

function startSession(res, user, status) {
  const token = id() + id()
  sessions.set(token, user)
  send(res, status, profileOf(user), { 'Set-Cookie': `session=${token}; Path=/; HttpOnly; SameSite=Lax` })
}

async function api(req, res, path) {
  const route = `${req.method} ${path}`
  if (route === 'POST /api/signup' || route === 'POST /api/login') {
    const { email = '', password = '' } = await readBody(req)
    const key = email.trim().toLowerCase()
    if (path === '/api/signup') {
      if (users.has(key)) throw new Refusal(409, 'EMAIL_TAKEN', 'That email already has an account.')
      const user = {
        email: key, password, diet: 'nonveg', allergens: [], unknown: [], chatAllergens: [], city: null, address: null,
        budget: null, cart: [], version: 0, orders: [], conversations: [],
      }
      users.set(key, user)
      return startSession(res, user, 201)
    }
    const user = users.get(key)
    if (!user || user.password !== password) throw new Refusal(401, 'BAD_LOGIN', 'Wrong email or password.')
    return startSession(res, user, 200)
  }

  if (path === '/api/group/guest') {
    const share = shares.get(req.headers['x-group-token'])
    if (!share || share.user.share !== share || !share.user.cart.length)
      throw new Refusal(404, 'LINK_NOT_FOUND', "This link isn't open any more. Ask your friend for a new one.")
    const host = share.user
    if (req.method === 'POST') {
      const { name, dish_id, quantity } = await readBody(req)
      const d = dishes.get(dish_id)
      if (!d || d.restaurant_id !== share.restaurant || !fits(host, d))
        throw new Refusal(409, 'NOT_AVAILABLE', "That can't be added to this order. Try a smaller number or another dish.")
      const line = host.cart.find((i) => i.dish_id === dish_id)
      if (line) line.quantity += quantity
      else host.cart.push({ dish_id, quantity })
      host.version++
      share.picks.push({ dish_id, guest_name: name, quantity })
    }
    return send(res, 200, {
      restaurant_name: restaurants.get(share.restaurant).name,
      dishes: [...dishes.values()]
        .filter((d) => d.restaurant_id === share.restaurant && fits(host, d))
        .map((d) => ({ dish_id: d.id, name: d.name, price: d.price, veg_type: d.veg_type, allergens: d.allergens })),
      picks: share.picks.map((p) => ({ guest_name: p.guest_name, dish_name: dishes.get(p.dish_id).name, quantity: p.quantity })),
    })
  }

  const token = /(?:^|; )session=([^;]+)/.exec(req.headers.cookie ?? '')?.[1]
  const u = sessions.get(token)
  if (route === 'POST /api/logout') {
    sessions.delete(token)
    res.writeHead(204, { 'Set-Cookie': 'session=; Path=/; Max-Age=0' })
    return res.end()
  }
  if (!u) throw new Refusal(401, 'NOT_LOGGED_IN', 'Log in first.')

  if (route === 'GET /api/profile') return send(res, 200, profileOf(u))
  if (route === 'PATCH /api/profile') {
    const changes = await readBody(req)
    if ('allergens' in changes) {
      const names = [...new Set(changes.allergens.map((a) => a.trim().toLowerCase().replace(/s$/, '')))].filter(Boolean)
      u.allergens = names.filter((a) => TRACKED.includes(a)).sort()
      u.unknown = names.filter((a) => !TRACKED.includes(a)).sort()
    }
    for (const field of ['diet', 'city', 'address', 'budget']) if (field in changes) u[field] = changes[field]
    return send(res, 200, profileOf(u))
  }
  if (route === 'POST /api/mcp-token')
    return send(res, 201, { token: `mock_${id()}${id()}`, token_type: 'bearer', expires_at: new Date(Date.now() + 90 * 864e5) })
  if (route === 'DELETE /api/mcp-token') return res.writeHead(204).end()

  if (route === 'GET /api/group') {
    if (!u.cart.length) u.share = u.earlierPicks = null
    const picks = [...(u.earlierPicks ?? []), ...(u.share?.picks ?? [])]
    return send(res, 200, { status: u.share ? 'open' : 'none', expires_at: u.share?.expires_at ?? null, picks })
  }
  if (route === 'POST /api/group') {
    const token = `${id()}${id()}`
    u.earlierPicks = [...(u.earlierPicks ?? []), ...(u.share?.picks ?? [])]
    u.share = { user: u, restaurant: dishes.get(u.cart[0].dish_id).restaurant_id, picks: [] }
    u.share.expires_at = new Date(Date.now() + 2 * 3600_000).toISOString()
    shares.set(token, u.share)
    return send(res, 201, { token, expires_at: u.share.expires_at })
  }
  if (route === 'DELETE /api/group') {
    u.earlierPicks = [...(u.earlierPicks ?? []), ...(u.share?.picks ?? [])]
    u.share = null
    return res.writeHead(204).end()
  }

  if (route === 'GET /api/weather') return send(res, 200, { state: process.env.MOCK_WEATHER || null })
  if (route === 'GET /api/cart') return send(res, 200, cartOf(u))
  if (route === 'DELETE /api/cart/allergens') {
    u.chatAllergens = []
    u.version++
    return send(res, 200, cartOf(u))
  }
  let match = /^\/api\/cart\/items\/([\w-]+)$/.exec(path)
  if (match && req.method === 'PUT') {
    const { quantity } = await readBody(req)
    if (!u.cart.some((i) => i.dish_id === match[1])) throw new Refusal(404, 'NOT_IN_CART', "That dish isn't in the cart.")
    setCart(u, u.cart.map((i) => (i.dish_id === match[1] ? { ...i, quantity } : i)).filter((i) => i.quantity > 0))
    return send(res, 200, cartOf(u))
  }

  if (route === 'GET /api/orders')
    return send(res, 200, u.orders.map((o) => ({
      ...orderOut(o), restaurant_name: o.restaurant_name, total: o.total, placed_at: new Date(o.placedAt).toISOString(),
    })))
  match = /^\/api\/orders\/([\w-]+)(\/events|\/cancel)?$/.exec(path)
  if (match) {
    const order = findOrder(u, match[1])
    if (match[2] === '/cancel') {
      if (!['PLACED', 'ACCEPTED', 'CANCELLED'].includes(statusOf(order)))
        throw new Refusal(409, 'TOO_LATE_TO_CANCEL', 'The kitchen has started on this order.')
      order.cancelled = true
      return send(res, 200, orderOut(order))
    }
    if (!match[2]) return send(res, 200, orderOut(order))
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
    let last = ''
    const tick = () => {
      const status = statusOf(order)
      if (status !== last) res.write(`event: order\ndata: ${JSON.stringify(orderOut(order))}\n\n`)
      last = status
      if (status === 'DELIVERED' || status === 'CANCELLED') {
        clearInterval(timer)
        res.end()
      }
    }
    const timer = setInterval(tick, 250)
    res.on('close', () => clearInterval(timer))
    return tick()
  }

  if (route === 'POST /api/chat') return chat(u, await readBody(req), res)
  if (route === 'GET /api/chat') return send(res, 200, view(u.conversations.at(-1)))
  match = /^\/api\/chat\/([\w-]+)$/.exec(path)
  if (match && req.method === 'GET') return send(res, 200, view(u.conversations.find((c) => c.id === match[1])))

  throw new Refusal(404, 'NOT_FOUND', 'No such route.')
}

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2', '.woff': 'font/woff',
}

function file(res, path) {
  const wanted = resolve(join(staticDir, path === '/' ? 'index.html' : path))
  if (!wanted.startsWith(staticDir + sep)) return send(res, 404, { code: 'NOT_FOUND' })
  try {
    const body = readFileSync(wanted)
    res.writeHead(200, { 'Content-Type': TYPES[extname(wanted)] ?? 'application/octet-stream', 'Content-Security-Policy': CSP })
    res.end(body)
  } catch {
    send(res, 404, { code: 'NOT_FOUND' })
  }
}

createServer(async (req, res) => {
  const path = new URL(req.url, 'http://localhost').pathname
  try {
    if (path.startsWith('/api/')) await api(req, res, path)
    else if (staticDir) file(res, path)
    else send(res, 404, { code: 'NOT_FOUND' })
  } catch (error) {
    if (res.headersSent) return res.destroy()
    if (error instanceof Refusal) return send(res, error.status, { code: error.code, message: error.message })
    console.error(error)
    send(res, 500, { code: 'INTERNAL', message: 'Mock server error.' })
  }
}).listen(port, '127.0.0.1', () => console.log(`mock on http://127.0.0.1:${port}${staticDir ? ' (serving the build)' : ''}`))
