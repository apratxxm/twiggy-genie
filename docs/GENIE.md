# Genie: chat contract

Builds on DESIGN.md, "Genie". This file fixes the interfaces that the agent, the web app and the evals share.

## HTTP

All routes use the web session cookie. Eval, MCP and Genie tokens don't work here.

`POST /api/chat` takes JSON and answers with `text/event-stream`.

```json
{"conversation_id": "...", "seen_turn": 3, "message": "1 to 1000 characters"}
{"conversation_id": "...", "seen_turn": 3, "answer": {"confirmation_id": "...", "yes": true}}
```

Send `message` or `answer` (a button press), never both. An unknown or another user's conversation is a 404. Leaving out `conversation_id` starts a new one, with a message only.

`seen_turn` is the last turn this page has shown, and is required with `conversation_id`. A yes, typed or pressed, counts only if it equals the pending card's turn. So a double click, a retry or a stale tab can't approve a card the user hasn't seen. The page raises `seen_turn` only on `done`, or after rendering `GET /api/chat/{id}`. After a broken stream it calls GET before sending again.

Refused before the stream starts, as ordinary JSON errors: `NOT_LOGGED_IN` 401, `CONVERSATION_NOT_FOUND` 404, `CONVERSATION_BUSY` 409 (another turn is running), `RATE_LIMITED` 429. A bad body is FastAPI's 422.

Each event is `event: <type>` and one line of JSON `data`:

| Event | Data |
|---|---|
| start | conversation_id, turn |
| text | delta |
| tool_start | id, name, arguments |
| tool_end | id, name, ok, summary (one short line written by code), error_code or null |
| cart | the CartOut fields. After every tool that changes or shows the cart |
| confirm | turn, kind, question, confirmation_id, reasons, total, cap or null, preview or null (Preview fields) |
| order | order_id, status, eta_minutes, total or null |
| error | code, message. The turn is over; `done` still follows. Codes: `NOTHING_TO_CONFIRM`, `LLM_UNAVAILABLE`, `LLM_LIMIT`, `TURN_LIMIT`, `TOOLS_UNAVAILABLE`, `INTERNAL` |
| done | tool_calls, llm_calls, input_tokens, output_tokens, model or null, latency_ms |

`confirm.kind` is `order` (first yes), `second` (above 2000, above budget, or an allergen we can't check) or `price_cap` (above what they said in chat). It ends the turn. `question` is written by code.

`GET /api/chat/{conversation_id}` lets a reload show the same thing:

```json
{"conversation_id": "...", "turn": 3, "busy": false, "pending": null,
 "messages": [{"turn": 3, "role": "user|assistant", "text": "...", "tools": [], "confirm": null, "order": null}]}
```

`tools`, `confirm` and `order` hold the event data above. `pending` is the full confirm data, or null when there is none or it expired. A button press is stored as the user text "Yes" or "No". While `busy`, the page polls every 2 seconds. `busy` is false once the claim is over 2 minutes old. `GET /api/chat` returns the latest conversation, or 404 `CONVERSATION_NOT_FOUND`.

`GET /api/orders/{order_id}/events` is SSE: an `order` event now and at each status change, ending at DELIVERED or CANCELLED, or after 4 minutes, when the browser reconnects. The page closes the stream itself on DELIVERED or CANCELLED.

## A turn

1. **Claim** the conversation with one conditional update (not busy, or its claim is over 2 minutes old). A claim has a random id; release and every state write require it, so an old owner can't overwrite a new one.
2. **Count it:** 60 turns a user and 150 an IP per day. Answers to a pending card don't count. 1,500 LLM calls a day in total, checked only before an LLM call, so a limit or a missing key never blocks a yes. All from settings.
3. **Read limits in code** (`twiggy/genie/understand.py`): a price cap for the whole order, allergens to avoid, and "veg only". They are kept on the conversation.
   - Allergens are attached to every search, add and preview, whatever the model sent. Any the cart doesn't already hold are first saved to the cart by a code-made `search_restaurants` call with `limit: 1`, so `get_menu` respects it too. `DELETE /api/cart/allergens` also clears them from the user's conversations, in the same transaction.
   - Veg only is forced on every search. Adding a dish, or raising its quantity, is refused with `DIET_BLOCKED` unless the dish is veg, looked up by id in the dishes table. `preview_order`, from the model or from code, is refused the same way, naming the dishes, while the cart holds one that isn't veg. A later message that asks for egg, meat or fish, or says veg only no longer applies, clears it ("no chicken" doesn't). Only the user's text can do this. The profile's diet still applies.
   - A new cap always replaces the old one. The cap and veg only are cleared once an order is placed.
4. **Pending card.** `seen_turn` gates only a yes. A no or any other message clears the card whatever `seen_turn` is. A card still pending when a turn ends takes that turn's number, in the same write, and is sent again as that turn's `confirm`.
   - *Yes* is a button press naming that id, or a message `is_clear_yes` accepts. A message that states an allergen, a cap or veg only is never a yes. For `price_cap`, the cap rises to that total and the `order` card is shown. Otherwise code marks the card `placing`, then calls `place_order`.
   - *No* is a button press, or a message that only declines ("no", "cancel", "mat karo"). Code answers "Not ordered. Your cart is still here." and the turn ends, with no LLM call.
   - *Anything else* clears the card and continues to step 5.
   - A yes with the wrong `seen_turn` or id gets `NOTHING_TO_CONFIRM`; a card that is still pending stays, and is sent again.
   - `place_order` answers: placed sends `order`. Second confirmation needed sends the `second` card. `CONFIRMATION_USED` with an order id calls `track_order` and sends `order`. `CONFIRMATION_EXPIRED`, `CART_CHANGED`, `PREVIEW_OUTDATED`, or `CONFIRMATION_USED` without an order: code says why, previews once and shows a new card, and never places in that turn. The new card's kind follows step 7. If that preview is refused, the card is cleared, code shows the message, and the turn ends. Any other refusal clears the card, code shows the message, and the turn ends.
5. **Ask or act.** `should_ask(message, has_context)` true, and Genie didn't ask last turn: code asks one question and the turn ends, with no LLM call. Context is a non-empty cart, or an earlier turn in this conversation that showed food.
6. **LLM loop:** at most 8 tool calls and 60 seconds. At 60 seconds an LLM call is cut off and no new tool call starts. Tool calls run one at a time, in order. At 60 seconds the turn ends with `TURN_LIMIT`. When the calls run out, a filled cart gets its card, or the model gets one last answer without calls; if it asks for another call, the turn ends with `TURN_LIMIT`. After 3 lookups that didn't have what was asked for, or 6 of any kind, the model is told once to stop searching. If the card for a filled cart is refused when the calls run out, the model is told why, so it can tell the user. A running tool call is awaited, for at most 15 seconds; that timeout applies to every tool call, including those made by code. A timed-out call has an unknown result: it is never retried, and the turn ends with `TOOLS_UNAVAILABLE`.
7. **A successful `preview_order` ends the loop.** The rest of that batch isn't run. Above the cap, the card is `price_cap`; otherwise `order`. This holds even if the time limit passed during the preview: send the card, not `TURN_LIMIT`.
   - **Code finishes what a small model leaves half done**, each at most once a turn. If the model stops after adding to the cart, code calls `preview_order` (one call beyond the 8), so the user gets a card. Not after a removal, or when they said not to order yet. If the model asked a question in that turn, only the card's button can order: a typed "yes" may be meant for the question. If its answer promises to look something up without a tool call, it is told so and asked again. The same goes for an empty answer; if the second is empty too, code answers.
   - **It can't claim what didn't happen.** If its answer says it picked, added or ordered something and the cart wasn't changed, shown or ordered in that turn, it is told so once. If its last answer still says so, code adds that nothing was added or ordered. Known limit: only an answer without a tool call is checked.
   - **Too many is questioned once.** If the model adds more of a dish than the largest number up to 20 in the user's message, nothing is added and it is told that number. The same call again goes through, because "2 each for 5 people" is 10. The card still shows the count.
   - **A swap is never silent** (`twiggy/genie/missing.py`). If a search for something the user named, in their own words, didn't have it, code searches once more at the end with only the user's limits, not the model's narrower ones, and not shown in the trace. If it still isn't there and the model didn't say so, code does, before the card. It stays quiet if the dishes in the cart have those words between them, small spelling mistakes allowed. It also speaks when the turn ends on a limit or without a model. At most 4 checks, none after 80 seconds. It reads the user's message, and the one before it if Genie had asked a question. Known limits: it only reads names in Latin script, because the dishes are named in English; it names two missing dishes at most; and a chicken curry next to a veg biryani counts as "chicken biryani".

**`place_order` is not in the tool list the model gets, and code refuses any tool name not offered this turn before it reaches `/mcp`.** Only step 4 calls it. The model can't order, whatever a prompt or a tool result says. `cancel_order` is offered only if the user's message this turn contains "cancel" and no card was pending when it began.

**Disconnects.** A tool call that has started is always awaited and its result saved, shielded from cancellation, with a timeout. Then the claim is released and the token revoked, also shielded. State is saved before its event is sent. The write that records the outcome of `place_order` clears the `placing` mark. If a turn starts with a `placing` card, code first locks the cart row and looks for an order with that confirmation id (a read-only service call). Found: save and send `order`, clear the card, and end the turn, whatever the message was. Not found: clear the mark and apply step 4.

**What the model sees of earlier turns:** the last 10 turns as user text, assistant text and a short code-written record: dishes shown (id, name, price), cart, card outcome, order id and status. No raw tool calls, and never a confirmation id.

## Model access

One client for OpenAI-compatible chat completions with streaming and tools. Two providers from the environment, `LLM_1_*` and `LLM_2_*` (BASE_URL, API_KEY, MODEL). The second can be another model at the same service, on the same key, or another service such as Groq; Ollama locally. Any failure (429, 5xx, timeout, a broken answer) before any text from that call moves the rest of the turn to the second. If both fail, or one fails after text has started, the turn ends with `LLM_UNAVAILABLE`, keeping the text and the cart. With no provider configured, the same. Keys never reach the browser, logs or errors.

The system prompt holds the rules of tone, the local time of day, the profile (diet, allergens, city, budget) and the names of dishes in up to 5 past orders. The profile, past orders, the order for a `placing` card and whether a dish is veg come from read-only service calls, the only exceptions to "no private route". Dish and restaurant names are dataset text and are marked as data. Hinglish gets Hinglish back.

## Reaching the tools

Genie issues itself a `genie` token that expires after 10 minutes and is revoked at the end of the turn, then uses the MCP SDK's client against the app's own `/mcp` through an in-process ASGI transport. It needs the app's lifespan. A refused token raises an exception group instead of a tool error; that becomes `TOOLS_UNAVAILABLE`. Error codes arrive as text (`Error executing tool x: CODE: message`) and are parsed in one place. Same middleware, auth and tools as any other client, without a second cold start or a network hop to itself. Strongest alternative: HTTP to PUBLIC_URL, which fails behind Vercel's preview protection and doubles function use.

## Rules the author writes

`twiggy/ask_or_act.py`: `should_ask(message, has_context) -> bool` and `is_clear_yes(message) -> bool`. English and Hinglish. "Yes but no peanuts" isn't a clear yes.

## Evals

Each intent uses a new normal user and a new conversation. The script never says yes to a `price_cap` card when the intent has `max_total`.
