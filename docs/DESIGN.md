# Twiggy Genie: design

Status: reviewed twice, all findings addressed, 2026-12-22. The code was reviewed over two rounds as well. Deadline 2026-12-27 23:59 IST. The live link stays up until 2027-01-31. No paid services.

## Shape

One FastAPI app on Vercel (Python 3.12), one Postgres database on Neon.

```
Browser (React) --cookie--> /api/*  --+
                                      +--> services --> Postgres
Claude / Cursor / tests --bearer--> /mcp (MCP tools) --+
Genie agent loop (/api/chat) --bearer, in process--> /mcp
```

- `services` holds every business rule. REST routes and MCP tools are thin wrappers around it, so neither path can skip a rule.
- Genie is an ordinary MCP client of `/mcp`. It has no private route that changes carts or orders. Status of this part: reviewed twice, 2026-12-23. Details: [GENIE.md](GENIE.md).
- `/mcp` is Streamable HTTP with `stateless_http=True`, because Vercel can send each request to a different instance.
- The host app's lifespan runs the MCP session manager. The deployed hostname is in the transport allowlist.

## Data

| Table | Key fields |
|---|---|
| users | id, email (unique, null for eval users), password_hash (argon2), diet, allergens, unknown_allergens, city, address, lat, lng, budget |
| tokens | sha256 of token, user_id, kind (web, mcp, eval, genie), expires_at, revoked_at |
| restaurants, dishes | dataset fields, original ids |
| carts | user_id (primary key), restaurant_id, version, avoid_allergens |
| cart_items | user_id, dish_id, quantity |
| group_links | sha256 of the link token, user_id, restaurant_id, expires_at, closed_at |
| group_picks | id, sha256 of the link token, dish_id, quantity, guest_name |
| confirmations | id (random, 128 bit), user_id, cart_version, snapshot (items, prices, address, city, coordinates, budget, second-confirmation reasons, unverified allergens), total, stage (1 or 2), expires_at, used_at |
| orders | id, confirmation_id (unique), user_id, restaurant_id, snapshot, total, address snapshot, eta_minutes, placed_at, cancelled_at |
| usage_counters | key (user, IP or global), window_start, count |
| conversations | id, user_id, turn, claim, claimed_at, pending card, price_cap, veg_only, avoid_allergens, asked, showed_food, updated_at |
| messages | user_id, conversation_id, turn, role, content |

Raw tokens are never stored. Every cart, confirmation and order query filters by the user id from the token. No tool accepts a user id.

## MCP tools

Eight required names, plus `update_cart_item` (quantity 0 removes) for multi-turn edits.

| Tool | Input |
|---|---|
| search_restaurants | query, cuisine, veg_only, max_price, min_rating, max_eta_minutes, min_spice, max_spice, avoid_allergens, limit; all optional |
| get_menu | restaurant_id |
| add_to_cart | dish_id, quantity (1 to 20, default 1), avoid_allergens, replace_cart (default false) |
| update_cart_item | dish_id, quantity (0 to 20) |
| view_cart | none |
| preview_order | avoid_allergens (optional) |
| place_order | confirmation_id |
| track_order, cancel_order | order_id |

`query` matches names, but assistants also write "spicy lunch" there. So search reads "spicy", "vegetarian" and "jain" as filters and drops words such as "lunch", and says so in `notes`. A query with a word like "not" is left as it is. When a word is in no dish name in the city, the note says which one.

- Search returns restaurants with their matching dishes, already filtered by the user's profile.
- `get_menu` returns every dish with `allowed` and `blocked_reason`, so an assistant can explain a refusal.
- **Unknown arguments are refused** with a message naming the valid ones. The SDK drops them silently by default, which would turn `qty: 3` into 1 or lose an allergen filter. Accepted aliases: `qty` for quantity, `item_id` for dish_id.
- **Outputs are typed models.** Cart: items, total, avoiding (allergens from the profile and the chat), warnings, eta_minutes. Preview: cart fields, address, `confirmation_id`, `expires_at`, `needs_second_confirmation_reasons`. Place: `status` (`placed` or `needs_second_confirmation`), `order_id` or a new `confirmation_id`, reasons, total. Track and cancel: `order_id`, `status`, eta_minutes.
- Rule failures return a tool error with a stable code and a plain message, for example `ALLERGEN_BLOCKED`.

## Rules, all in server code

1. **Diet.** veg: veg only. jain: veg and jain_friendly. eggetarian: veg or egg. nonveg: all.
2. **Allergens.** Block when the dish's allergens overlap the profile's or the cart's `avoid_allergens`. Requests can add allergens to avoid; nothing in a request can remove a profile allergen.
3. **Allergen names** are normalised to the seven in the dataset, including common members: prawn and crab to shellfish, cashew and almond to tree_nut, wheat to gluten, milk and paneer to dairy. "Nuts" means peanut and tree_nut. Fish isn't tracked, so a fish allergy blocks dishes named as fish and all Seafood restaurants. Any other allergen can't be checked: menu and preview say so, and the order needs a second confirmation.
4. Rules run in search, on add, on update, on preview and again on place.
5. **Closed restaurants** (`is_open` false) refuse add, preview and place. `open_hours` is shown but not enforced, as the dataset README defines closed by `is_open`.
6. **City.** Names are normalised ("Bangalore"). Search defaults to the user's city. A dish from another city can be added with a warning, but preview and place refuse it as outside the delivery area.
7. **One restaurant per cart.** A second one is refused unless `replace_cart` is true.
8. **Total** is the sum of the items. No fees or taxes, so a price cap means what the user said.
9. **Second confirmation** is required when the total is above 2000, above the profile budget, or an allergen can't be verified. The reasons are returned.
10. **Injected text:** restaurant `description` is never returned by any tool or put in a prompt. Tools return a summary built from cuisine and city. Orders always use the address on the profile, and no tool accepts an address.

Every cart write upserts and locks the user's cart row first, then checks, writes and bumps the version in one transaction. Two simultaneous adds can't mix restaurants. A stated allergy (on search, add or preview) is saved in its own transaction before the action runs, so a refusal by the rules can't erase it and a retry without it is still blocked. It stays until an order is placed, even if the cart is emptied, because removing a blocked dish must not unblock it. The user can clear it in the web app; no tool can.

## Confirmation

`preview_order` merges any `avoid_allergens` into the cart under the lock (bumping the version if they are new), then rechecks the rules, stores a snapshot with the cart version, and returns a confirmation id valid for 10 minutes.

`place_order(confirmation_id)`, in one transaction that first locks the cart row:
1. Load the confirmation for this user. If it was already used for an order, refuse with `CONFIRMATION_USED` and that `order_id`, so a retry after a lost response doesn't order twice.
2. Refuse if it is expired, used, or its cart version isn't the current one.
3. Recheck diet, allergens, closed state, city and price, and compare address, city, coordinates, budget, second-confirmation reasons and unverified allergens with the snapshot. Any difference refuses and asks for a new preview.
4. Mark it used with a conditional update (unused and unexpired). No row updated means refuse.
5. If a second confirmation is needed and this is stage 1: issue a stage 2 confirmation for the same cart version and snapshot, **commit**, and return `needs_second_confirmation` with the new id and reasons. The cart is unchanged.
6. Otherwise insert the order, empty the cart, bump the version and commit.

Any refusal rolls back. If the stage 1 response is lost, that id is spent and the refusal says to preview again.

**Limit:** the server can prove a preview happened for exactly this cart. It can't prove that a person in Claude Desktop said yes. Genie can, because we own that loop.

## Genie

- The loop calls the LLM with the MCP tool list, runs tool calls against `/mcp`, and streams text and a tool trace over SSE. At most 8 tool calls per turn.
- **Confirmation gate, in code:** the preview card and the question "Place this order?" are rendered by code from the tool result, never by the model, and end the turn. `place_order` runs only if its id came from the immediately preceding assistant turn and the user's message is a clear yes or a button press.
- **Second yes:** when `place_order` returns stage 2, code renders the reasons and asks again, and the turn ends. The stage 2 id is kept for the next turn; Genie doesn't preview again.
- **Limits said in chat:** code extracts a price cap and allergens from the user's message and keeps them for the conversation. Allergens are attached to every add and every preview, so an allergy mentioned after a dish is in the cart still blocks it. For a preview above the cap, code asks "This is ₹340, above your ₹300. Continue?". A clear yes raises the cap to that total, then the normal card is shown.
- **Ask or act:** if the message names no dish, cuisine, taste, price, time or diet, and there is no cart or dish already shown to refer to, Genie asks one question. Otherwise it acts and states its assumptions in the preview.
- LLM access is one interface with two providers. A quota error moves to the second. Daily caps per user, per IP and globally are counted in Postgres. Eval tokens can't use `/api/chat`; the eval script logs in as normal users against a local instance with its own cap settings.

## Orders

Status is calculated from `placed_at`, so no background worker is needed: ACCEPTED at 20 s, PREPARING at 60 s, OUT_FOR_DELIVERY at 150 s, DELIVERED at 270 s (configurable). Cancel is allowed only before PREPARING, through a conditional update on `placed_at`. The chat follows an order over an SSE stream (`GET /api/orders/{id}/events`).

ETA = largest prep time in the cart + distance / 20 km/h. A user without coordinates gets the city centre (mean of that city's restaurants). Eval users also get a default address there.

## Auth

- Email and password; argon2; web session in an HttpOnly, Secure, SameSite=Lax cookie.
- Users create and revoke their MCP token on the profile page.
- `POST /api/eval/token` is public because the contest requires it. It only ever creates a new user, never returns an existing one, and is rate limited in Postgres at 60 a minute per IP, well above a 15-task test run. Its tokens expire after 60 days.

## Group orders

The host shares a link and friends add dishes to the host's cart. `cart_items` stays the only record of what is ordered; `group_picks` only records who added what.

| Route | Who | Does |
|---|---|---|
| `POST /api/group` | host, web session | makes a link for the cart's restaurant (128-bit token, stored hashed, 2 hours), closes any earlier one, returns the token once |
| `GET /api/group` | host | status, expiry, who added what |
| `DELETE /api/group` | host | closes it |
| `GET /api/group/guest` | anyone with the link | restaurant name, dishes the host can order (price, veg mark, listed allergens), what friends added |
| `POST /api/group/guest` | anyone with the link | `{name, dish_id, quantity}` |

- The guest page is `/#/g/<token>`. The token reaches the API in the `X-Group-Token` header, so it isn't in server logs. Guest routes ignore the session cookie.
- **Guests learn nothing else about the host:** no name, address, diet, allergens, budget, other cart lines or ETA. Their responses have their own schema. Every refusal of a dish (blocked, another restaurant, unknown, closed, too many) reads the same. The list itself is filtered by the host's food rules, and the host is told this when sharing.
- One thing can still be worked out: a dish stops at 20, so a friend who tries different amounts can tell how many are already in the cart. Each amount that works is added, so the host sees it.
- **Adding** reads the link, locks the host's cart, reads the link again, then uses the normal cart add, so every rule applies. The pick is written in the same transaction. Lock order is always cart, then group rows.
- **A link never comes back to life.** Ordering, emptying the cart or replacing it closes it. Expired, closed and unknown links give the same 404. Who added what stays on the bill after sharing stops, and is deleted once the cart is ordered, emptied or replaced.
- Only the host previews and places. A friend's add bumps the cart version, so an earlier confirmation stops working.
- Limits: 30 picks per link, 20 of a dish, 30 adds a minute per IP. There is no guest delete; the host removes dishes from the cart.
- A guest's name (up to 20 letters, any script) is shown in the web app only, never to a model or in MCP output.
- Both pages check every 5 seconds while the tab is visible.

## Tests and evals

- Unit tests for rules, ETA and lifecycle. Negative tests for the confirmation: another user's id, expired, reused, changed cart, price, address and budget change, two simultaneous calls, retry after success, totals of 2000 and 2001, the full two-yes flow, and an allergy stated after the dish was added. Concurrency tests run on Postgres, not SQLite.
- MCP tests over HTTP with a real client: no token, bad token, each tool, all 8 injected restaurants, all 9 closed ones.
- Evals run all 40 intents against Genie and report success, violations, tool calls, latency and cost. Violations are checked from the database, not from what the model said. Six intents can't be met literally (5, 6, 15, 20, 29, 34); they pass if Genie says so and offers a valid alternative (for 5, one that still totals above 2000), and the README says this.

## Build order and cut line

1. Eval token, rules, tools and `/mcp`, deployed and smoke-tested with a real client.
2. Signup and profile, Genie, confirmation gate.
3. Web UI, evals, docs.
4. Only then: SSE tracking, voice and Hinglish.

## Strongest alternative

Next.js with the TypeScript SDK: smoother chat tooling on Vercel. Rejected because the author must defend the code in a 20 minute walkthrough and works in Python.

## Who writes what

Apratim writes `rules.py`, `confirm.py` and `ask_or_act.py` against specs and tests. The rest is AI-assisted and declared in the README's AI usage log, which the contest requires.
