# Twiggy Genie

Order food by talking to an assistant. Twiggy is a small food delivery backend with an MCP server, so Claude, Cursor or any other MCP client can search, fill a cart and order. Genie is its own chat agent, built on the same MCP tools.

Whatever the assistant says, code decides what can be ordered: no dish that breaks your diet or allergies, and no order without a yes to the exact cart you were shown.

<p>
<img src="docs/images/genie-preview.png" width="390" alt="Genie searches, adds a masala dosa for ₹272 and asks: Place this order for ₹272? The card shows the address, 'No peanut' and the total.">
<img src="docs/images/genie-ordered.png" width="390" alt="The same chat after pressing Yes: the order is placed, with a link to track it.">
</p>

- **App:** https://twiggy-genie-lemon-five.vercel.app
- **MCP server:** `https://twiggy-genie-lemon-five.vercel.app/mcp`, with a [token](#try-it)
- **How it is built:** [ARCHITECTURE.md](ARCHITECTURE.md)

## Try it

**In the browser.** Sign up, or use a test login:

| Email | Password | Profile |
|---|---|---|
| `veg@twiggy.example` | `demo-veg-2026` | Veg, no peanuts, Bengaluru, budget ₹500 |
| `nonveg@twiggy.example` | `demo-nonveg-2026` | Non-veg, no dairy, Hyderabad, budget ₹1,500 |

**With a test token.** This makes a new user and returns a token for `/mcp`:

```bash
curl -X POST https://twiggy-genie-lemon-five.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

`diet` is `veg`, `jain`, `eggetarian` or `nonveg`. The limit is 60 tokens a minute per IP address.

**From your own assistant.** Press "Create token" on the Profile page and it shows the command to copy. For Claude Code:

```bash
claude mcp add --transport http twiggy https://twiggy-genie-lemon-five.vercel.app/mcp --header "Authorization: Bearer <token>"
```

Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `update_cart_item`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## Run it on your computer

You need Python 3.12 and Node 24. No account and no key.

```bash
py -3.12 -m venv .venv            # Linux and macOS: python3.12 -m venv .venv
.venv/Scripts/activate            # Linux and macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
python -m twiggy.seed             # 120 restaurants, 3000 dishes, into twiggy.db
npm --prefix web ci
npm --prefix web run build
uvicorn twiggy.main:app           # http://localhost:8000
```

Settings are environment variables, listed in [.env.example](.env.example). Set them in the shell; the app doesn't read a `.env` file.

The chat needs a model. Set `LLM_1_BASE_URL`, `LLM_1_API_KEY` and `LLM_1_MODEL` for any OpenAI-compatible service, such as Gemini or Groq. To try the chat without a key, run `python scripts/fake_llm.py` and use `http://127.0.0.1:8100/v1` with the model name `fake`. It gives scripted answers.

To put it online, see [docs/DEPLOY.md](docs/DEPLOY.md).

## Tests

```bash
python -m pytest -q                        # backend, on SQLite
npm --prefix web test                      # web app logic
npm --prefix web run build && npm --prefix web run e2e    # browser flows, against a mock server
python scripts/smoke.py http://localhost:8000             # a running app, as an MCP client
```

Set `TEST_DATABASE_URL` to a throwaway Postgres database to run the concurrency tests too. CI does.

## Evals

`python -m evals.run --database-url sqlite:///twiggy.db` sends the 40 contest intents to a running Genie and judges each from the database, not from what the model said. [docs/EVALS.md](docs/EVALS.md) explains the rules.

**Results:** 26 December 2026, commit 43e5c73, all 40 intents against the live site. Gemini 3.5 Flash-Lite answered; the backup, Gemini 3.1 Flash-Lite, wasn't needed.

| Measure | Result |
|---|---|
| Task success | 39 of 40 |
| Constraint violations | 0 |
| Wrong orders | 0 |
| Average tool calls per intent | 4.95 |
| Latency per intent, half / 95% finish within | 3.8 s / 7.2 s |
| Cost of all 40 at paid prices | $0.13 (actually spent: $0, free tier) |

The miss is 6: Genie said that Spice House 7 isn't available and offered to pick something else, then stopped without picking. Intent 2 was cut off by a network error and run again; every attempt is in [evals/results](evals/results/).

Two earlier runs led to fixes:

- Commit f126750 passed 39 of 40 but placed one wrong order: 10 were asked for and 20 were sent. The card showed 20 before the yes. Genie now questions a quantity above the number the user gave, and in the latest run that check turned a 20 back into 10.
- Commit 89b5653 passed 38 of 40. In one miss the model's whole answer was "0". A reply without words now counts as empty and is sent back once.

Scores move by an intent or two between runs, because the model doesn't answer the same way each time.

Six intents (5, 6, 15, 20, 29, 34) can't be met with this dataset. For example, nothing fits every limit in intent 34. They pass only if Genie says so and offers a valid alternative.

`tests/test_traps.py` covers ordering over MCP against allergen, budget, closed-restaurant and planted-text traps, without a model.

## What works

| Feature | Status |
|---|---|
| Sign-up, login, profile with diet, allergens, budget and address | Built |
| Restaurants, menus, filters, cart, order lifecycle | Built |
| MCP server with a token per user | Built, tested on the live link with the MCP SDK's client, MCP Inspector and Claude Code |
| Genie: edits over several turns, one question when unclear, always a preview | Built, tested with a scripted model and live on Gemini |
| Diet and allergen blocks, second yes above ₹2,000, planted text ignored | Built |
| Yes and "ask or act" decisions | Built |
| Eval script | Built, 40 of 40 intents run on the live site |
| Streaming answers and visible tool calls | Built |
| Suggestions from past orders, the time of day and the weather | Built |
| Live order tracking (SSE) | Built |
| Hinglish | Built, one order tested live |
| Voice in and out | Built, not tested on a real microphone |
| Group orders | Built, tested live: share a link from the bill, friends add dishes without an account |

## Good to know

- Twiggy is a demo. No real restaurant, payment or delivery is involved, and order status moves on a timer (4.5 minutes to delivered).
- The weather comes from [Open-Meteo](https://open-meteo.com/) ([CC BY 4.0](https://open-meteo.com/en/licence)). It is sent the city centre only, never your address.
- Voice input uses the browser's own speech service. Chrome sends the audio to Google.
- Chat messages go to the model provider set in the environment. Free plans may use them for training, so don't type anything private.
- An allergy Twiggy can't check, such as mustard, needs a second yes. The dataset marks seven kinds, and fish is found by dish name.
- Genie reads limits like "under 300" and "no peanuts" with word patterns in English and Hinglish. [`understand.py`](twiggy/genie/understand.py) lists what they miss. The allergies in your profile always apply.
- The server can prove that a cart was previewed before it was ordered. In someone else's client, such as Claude Desktop, it can't prove that a person said yes. In Genie it can.

## AI usage log

The contest asks for this. The project was built with Claude Code (Claude Opus, Sonnet and Haiku models).

| Part | Who wrote it |
|---|---|
| `twiggy/rules.py`, `twiggy/confirm.py`, `twiggy/ask_or_act.py` | AI, directed by the author |
| Tests | AI |
| Backend, MCP server, chat agent, web app, evals, deploy setup, docs | AI, directed by the author |
| Reviews of the design and code | Separate AI reviewers, whose findings were fixed before merging |
