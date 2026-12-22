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

`seen_turn` is the last turn this page has shown, and is required with `conversation_id`. A yes, typed or pressed, counts only if it equals the pending card's turn. So a double click, a retry or a stale tab can't approve a card the user hasn't seen.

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

`tools`, `confirm` and `order` hold the event data above. `pending` is the full confirm data, or null when there is none or it expired. A button press is stored as the user text "Yes" or "No". While `busy`, the page polls every 2 seconds. `GET /api/chat` returns the latest conversation, or 404 `CONVERSATION_NOT_FOUND`.

`GET /api/orders/{order_id}/events` is SSE: an `order` event now and at each status change, ending at DELIVERED or CANCELLED, or after 4 minutes, when the browser reconnects. The page closes the stream itself on DELIVERED or CANCELLED.

## A turn

1. **Claim** the conversation with one conditional update (not busy, or its claim is over 2 minutes old). A claim has a random id; release and every state write require it, so an old owner can't overwrite a new one.
2. **Count it:** 60 turns a user and 150 an IP per day. Answers to a pending card don't count. 1,500 LLM calls a day in total, checked only before an LLM call, so a limit or a missing key never blocks a yes. All from settings.
3. **Read limits in code** (`twiggy/genie/understand.py`): a price cap for the whole order, allergens to avoid, and "veg only". They are kept on the conversation.
   - Allergens are attached to every search, add and preview, whatever the model sent. A newly stated one is first saved to the cart by a code-made `search_restaurants` call with `limit: 1`, so `get_menu` respects it too. `DELETE /api/cart/allergens` also clears them from the user's conversations, in the same transaction.
   - Veg only is forced on every search. An add is refused with `DIET_BLOCKED` unless a tool result in this conversation showed that dish as veg.
   - A new cap always replaces the old one. The cap and veg only are cleared once an order is placed.
4. **Pending card.** Applies only if `seen_turn` is its turn.
   - *Yes* is a button press naming that id, or a message `is_clear_yes` accepts. A message that states an allergen, a cap or veg only is never a yes. For `price_cap`, the cap rises to that total and the `order` card is shown. Otherwise code calls `place_order`.
   - *No* is a button press, or a message that only declines ("no", "cancel", "mat karo"). Code answers "Not ordered. Your cart is still here." and the turn ends, with no LLM call.
   - *Anything else* clears the card and continues to step 5.
   - A yes with the wrong `seen_turn` or id gets `NOTHING_TO_CONFIRM`; a card that is still pending stays, and is sent again.
   - `place_order` answers: placed sends `order`. Second confirmation needed sends the `second` card. `CONFIRMATION_USED` with an order id calls `track_order` and sends `order`. `CONFIRMATION_EXPIRED`, `CART_CHANGED`, `PREVIEW_OUTDATED`, or `CONFIRMATION_USED` without an order: code says why, previews once and shows a new card, and never places in that turn. Any other refusal clears the card, code shows the message, and the turn ends.
5. **Ask or act.** `should_ask(message, has_context)` true, and Genie didn't ask last turn: code asks one question and the turn ends, with no LLM call. Context is a non-empty cart, or an earlier turn in this conversation that showed food.
6. **LLM loop:** at most 8 tool calls and 60 seconds, a hard limit that includes a call in progress. Tool calls run one at a time, in order. Reaching a limit ends the turn with `TURN_LIMIT`.
7. **A successful `preview_order` ends the loop.** The rest of that batch isn't run. Above the cap, the card is `price_cap`; otherwise `order`.

**`place_order` is not in the tool list the model gets, and code refuses any tool name not offered this turn before it reaches `/mcp`.** Only step 4 calls it. The model can't order, whatever a prompt or a tool result says. `cancel_order` is offered only if the user's message this turn contains "cancel" and no card was pending when it began.

**Disconnects.** A tool call that has started is always awaited and its result saved, shielded from cancellation, with a timeout. Then the claim is released and the token revoked, also shielded. State is saved before its event is sent. A pending card is cleared only in the write that records the outcome of `place_order`. After an unknown outcome it stays, so the next yes finds the order through `CONFIRMATION_USED`.

**What the model sees of earlier turns:** the last 10 turns as user text, assistant text and a short code-written record: dishes shown (id, name, price), cart, card outcome, order id and status. No raw tool calls, and never a confirmation id.

## Model access

One client for OpenAI-compatible chat completions with streaming and tools. Two providers from the environment, `LLM_1_*` and `LLM_2_*` (BASE_URL, API_KEY, MODEL). Planned: Gemini, then Groq; Ollama locally. A 429, 5xx or timeout before any text from that call moves the rest of the turn to the second. If both fail, or one fails after text has started, the turn ends with `LLM_UNAVAILABLE`, keeping the text and the cart. With no provider configured, the same. Keys never reach the browser, logs or errors.

The system prompt holds the rules of tone, the local time of day, the profile (diet, allergens, city, budget) and the names of dishes in up to 5 past orders. The profile and past orders come from read-only service calls, the one exception to "no private route". Dish and restaurant names are dataset text and are marked as data. Hinglish gets Hinglish back.

## Reaching the tools

Genie issues itself a `genie` token that expires after 10 minutes and is revoked at the end of the turn, then uses the MCP SDK's client against the app's own `/mcp` through an in-process ASGI transport. It needs the app's lifespan. A refused token raises an exception group instead of a tool error; that becomes `TOOLS_UNAVAILABLE`. Error codes arrive as text (`Error executing tool x: CODE: message`) and are parsed in one place. Same middleware, auth and tools as any other client, without a second cold start or a network hop to itself. Strongest alternative: HTTP to PUBLIC_URL, which fails behind Vercel's preview protection and doubles function use.

## Rules the author writes

`twiggy/ask_or_act.py`: `should_ask(message, has_context) -> bool` and `is_clear_yes(message) -> bool`. English and Hinglish. "Yes but no peanuts" isn't a clear yes.

## Evals

Each intent uses a new normal user and a new conversation. The script never says yes to a `price_cap` card when the intent has `max_total`.
