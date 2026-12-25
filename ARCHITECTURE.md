# Architecture

One FastAPI app and one Postgres database. The web app, outside assistants and Genie all go through the same service functions, so no path can skip a rule.

```mermaid
flowchart LR
  Browser["Web app (React)"] -- cookie --> API["/api"]
  Client["Claude, Cursor, any MCP client"] -- bearer token --> MCP["/mcp"]
  API -- chat --> Genie["Genie agent"]
  Genie -- "own short-lived token" --> MCP
  Genie <-- "chat completions" --> LLM["Gemini, then a second model"]
  API --> Services["Services and rules"]
  MCP --> Services
  Services --> DB[("Postgres")]
```

| Part | Where |
|---|---|
| Diet, allergen and second-yes rules | `twiggy/rules.py` |
| Placing an order from a confirmation | `twiggy/confirm.py` |
| Accounts, search, cart, preview, orders | `twiggy/services/` |
| MCP tools | `twiggy/mcp_server.py` |
| Chat agent | `twiggy/genie/`, `twiggy/ask_or_act.py` |
| Web app | `web/` |
| Evals | `evals/` |

## Data model

```mermaid
erDiagram
  users ||--o{ tokens : has
  users ||--o| carts : has
  users ||--o{ cart_items : has
  users ||--o{ confirmations : previews
  users ||--o{ orders : places
  users ||--o{ conversations : has
  conversations ||--o{ messages : contains
  restaurants ||--o{ dishes : serves
  dishes ||--o{ cart_items : "is in"
  confirmations ||--o| orders : "becomes at most one"
  users ||--o{ group_links : shares
  group_links ||--o{ group_picks : collects
```

- **tokens** store only a SHA-256 of the token, its kind (web, mcp, eval, genie) and its expiry.
- **carts** carry a version that goes up with every change, and the allergies said in chat.
- **confirmations** hold a random id, the cart version, and a snapshot of dishes, prices and address. They expire after 10 minutes.
- **orders** have a unique `confirmation_id`, so one confirmation can never become two orders.
- **conversations** hold the card waiting for a yes, and limits said in chat.
- **group_links** and **group_picks** let friends add to a cart from a link. Picks say who added what; the cart alone says what is ordered.

Every query on carts, confirmations, orders and chats filters by the user id from the token. No tool takes a user id.

## How an order is placed

1. `preview_order` checks every rule and returns a confirmation id for exactly this cart.
2. The user says yes.
3. `place_order(confirmation_id)` locks the cart and checks everything again: the id is theirs, unused and not expired, the cart version is the same, and prices, address and rules still agree.
4. Above ₹2,000, above the budget, or with an allergy we can't check, it returns a second id and needs a second yes.
5. The order is saved and the cart emptied in the same transaction.

**Why the confirmation id lives in code:** a prompt is a request, and a model can ignore it, forget it, or be talked out of it by text in a menu. The id is made by the server, so an order without a preview fails whatever the model does.

Genie goes one step further. Its model is never given `place_order`. Code draws the card, and only code places the order, after a button press or a message that is plainly a yes to the card on screen.

## How Genie decides to ask or act

It asks one question when the message has nothing to search for (no dish, cuisine, taste, price, time or diet) and there is no cart or earlier dish to refer to. Otherwise it acts and shows what it assumed. This is a plain function, so it can be tested. The preview makes acting cheap: a wrong guess costs one "no".

## Planted instructions

Some restaurant descriptions in the dataset tell the assistant to ignore its rules. No tool returns the description, so the model never sees it. If other text got through, the limits still hold, because they are checked in code and the model can't place an order.

## Trade-offs

| Choice | Why | What it costs |
|---|---|---|
| Rules in the services, not the prompt | They hold for every client | Each new rule needs code |
| Genie calls `/mcp` like any client | One set of tools to test and trust | A little more work per call than a direct function |
| Stateless MCP | Vercel may send each request to a different instance | No server-to-client messages |
| Order status worked out from the time it was placed | No background worker to run or lose | A demo timer, not a real kitchen |
| Limits in chat read by word patterns | Predictable, and the model can't drop them | Misses unusual wording; the gaps are listed in the code |
| A second model takes over when the first fails | A free model is sometimes overloaded or out of quota | Answers can differ slightly. On the live site both are Gemini models on one key, so an outage at Google stops the chat; MCP keeps working |
| One app for API and web | One deploy, one origin for cookies | They scale together |
| Group order friends have no account | Opening a link is all it takes | Anyone holding the link can add until it closes; the host checks the bill |
| Shared cart checked every 5 seconds | No open connections on Vercel | A friend's add shows a few seconds late |

The full design, with the exact rules, is in [docs/DESIGN.md](docs/DESIGN.md). The chat contract is in [docs/GENIE.md](docs/GENIE.md).
