# Genie: chat contract

Builds on DESIGN.md, "Genie". This file fixes the interfaces that the agent, the web app and the evals share.

## HTTP

All routes use the web session cookie. Eval, MCP and Genie tokens don't work here.

`POST /api/chat` takes JSON and answers with `text/event-stream`.

```json
{"conversation_id": "optional", "message": "1 to 1000 characters", "answer": {"confirmation_id": "...", "yes": true}}
```

Send `message` or `answer` (a button press), never both. An unknown or another user's conversation is a 404. Leaving out `conversation_id` starts a new one.

Refused before the stream starts, as ordinary JSON errors: `NOT_LOGGED_IN` 401, `CONVERSATION_NOT_FOUND` 404, `CONVERSATION_BUSY` 409 (another turn is running), `RATE_LIMITED` 429, `LLM_NOT_CONFIGURED` 503.

Each event is `event: <type>` and one line of JSON `data`:

| Event | Data |
|---|---|
| start | conversation_id, turn |
| text | delta |
| tool_start | id, name, arguments |
| tool_end | id, name, ok, summary (one short line written by code), error_code or null |
| cart | the CartOut fields. After every tool that changes or shows the cart |
| confirm | kind, question, confirmation_id, reasons, total, cap or null, preview or null (Preview fields) |
| order | order_id, status, eta_minutes, total or null |
| error | code, message. The turn is over; `done` still follows |
| done | tool_calls, llm_calls, input_tokens, output_tokens, model or null, latency_ms |

`confirm.kind` is `order` (first yes), `second` (above 2000, above budget, or an allergen we can't check) or `price_cap` (above what they said in chat). It ends the turn. `question` is written by code.

`GET /api/chat/{conversation_id}` returns `{"conversation_id", "messages": [{"role": "user|assistant", "text", "tools": [tool_end data]}], "pending": <confirm data or null>}`, so that a reload shows the same thing. `GET /api/chat` returns the same for the latest conversation, or 404 `CONVERSATION_NOT_FOUND`.

`GET /api/orders/{order_id}/events` is SSE: an `order` event now and at each status change, ending at DELIVERED or CANCELLED, or after 4 minutes, when the browser reconnects.

## A turn

1. Claim the conversation with one conditional update (not busy, or its claim is over 2 minutes old). Always release it, also when the client disconnects.
2. Count it: 60 turns a user and 150 an IP per day, 1,500 LLM calls a day in total. All from settings.
3. Code reads a price cap and allergens from the message and stores them on the conversation. Allergens are attached to every search, add and preview, whatever the model sent. A cap is for the whole order.
4. If a confirmation is pending from the previous assistant turn: a button press naming that id, or a message `is_clear_yes` accepts, says yes. For `price_cap`, yes raises the cap to that total and shows the `order` card. Otherwise code calls `place_order` over MCP. Anything else clears the pending confirmation, and an ordinary message continues to step 5. A button press for any other id is refused with `NOTHING_TO_CONFIRM`. A message that states a new allergen or a lower cap is never a yes.
5. `should_ask(message, has_context)` true, and Genie didn't ask last turn: code asks one question and the turn ends, with no LLM call. Context is a non-empty cart, or an earlier turn in this conversation that showed food.
6. Otherwise the LLM loop: at most 8 tool calls and 60 seconds.
7. A successful `preview_order` ends the loop. Above the cap, the card is `price_cap`; otherwise `order`.

**`place_order` is not in the tool list the model gets.** Only step 4 calls it. The model can't order, whatever a prompt or a tool result says. `cancel_order` runs only if the user's message this turn contains "cancel".

## Model access

One client for OpenAI-compatible chat completions with streaming and tools. Two providers from the environment, `LLM_1_*` and `LLM_2_*` (BASE_URL, API_KEY, MODEL). Planned: Gemini, then Groq; Ollama locally. A 429, 5xx or timeout before any text from that call moves the rest of the turn to the second. Keys never reach the browser, logs or errors.

The system prompt holds the rules of tone, the local time of day, the profile (diet, allergens, city, budget) and the names of dishes in up to 5 past orders. Dish and restaurant names are dataset text and are marked as data. Hinglish gets Hinglish back.

## Reaching the tools

Genie issues itself a `genie` token that expires after 10 minutes and is revoked at the end of the turn, then uses the MCP SDK's client against the app's own `/mcp` through an in-process ASGI transport. Same middleware, auth and tools as any other client, without a second cold start or a network hop to itself. Strongest alternative: HTTP to PUBLIC_URL, which fails behind Vercel's preview protection and doubles function use.

## Rules the author writes

`twiggy/ask_or_act.py`: `should_ask(message, has_context) -> bool` and `is_clear_yes(message) -> bool`. English and Hinglish.
