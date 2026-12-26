# Twiggy Genie

A food-ordering assistant built on an MCP server. You tell Genie what you want ("something spicy and veg under ₹300, no peanuts") and it searches restaurants, builds a cart, shows you a preview and places the order only after you say yes.

The same MCP server works with any MCP client: Claude Desktop, Cursor, MCP Inspector or your own agent.

**Live:** https://twiggy-pzt4.onrender.com (API docs at [/docs](https://twiggy-pzt4.onrender.com/docs))

![A spicy dish under ₹300 without peanuts, "make it two", yes, and live tracking](docs/demo.gif)

(Order tracking is sped up 60 times in this recording.)

## What it does

- **Orders by chat**, with every tool call visible, multi-turn edits ("make it two", "swap it for something less spicy") and a live cart.
- **Keeps you safe in code:** diet, allergies, closed restaurants, the ₹2,000 rule and a real yes before every order.
- **Live tracking** in the chat and on the Orders page.
- **Remembers your usual** from past orders.
- **Suggests dishes** for the time of day and the weather in your city.
- **Hinglish and Hindi**, typed or spoken. **Voice** input and replies read aloud use the browser's speech engine (best in Chrome).
- **Group orders:** share a link, and friends add their own dishes without an account, each checked against their own diet and allergies.
- **Works in Claude, Cursor and others:** create a token on the Connect page and paste the ready-made config.

[ARCHITECTURE.md](ARCHITECTURE.md) explains the design. [EVAL_LOG.md](EVAL_LOG.md) lists what the evals found and how it was fixed.

## Test login

| Email | Password | Profile |
|---|---|---|
| `demo@twiggy.example` | `twiggy-demo-2026` | Veg, peanut allergy, ₹500 budget, Indiranagar in Bengaluru |

This account is shared, so its cart, orders and profile may have been changed by someone else. For a clean one, sign up in the app: any email address works and none is verified. For API and MCP tests, use a [test token](#test-token) instead.

## Feature status

| Feature | Status |
|---|---|
| Sign-up, login, profile, MCP tokens | Done |
| Restaurants, menus, cart, orders, simulated delivery status | Done |
| MCP server: 12 tools, a login for each user, confirmation flow | Done. Tested with MCP Inspector (command line) and [by hand in Claude Code](#mcp-server), not yet in Claude Desktop or Cursor |
| Genie chat: streaming, visible tool calls, multi-turn edits | Done |
| Diet, allergy, budget, closed-restaurant and prompt-injection rules | Done, enforced on the server |
| Evals | Done, one command |
| Live tracking, "your usual" | Done |
| Hinglish and Hindi | Done |
| Time and weather suggestions | Done |
| Group orders | Done |
| Voice | Done, also tried by hand with a real microphone |
| One-click connection from Claude (OAuth) | Not built |
| Comparison of several AI models | Not done |

## Eval results

`gpt-6-luna`, low reasoning effort, 26 Dec 2026, each intent run twice on a local server:

| | 40 sample intents | 26 cases of our own | 12 held-out cases |
|---|---|---|---|
| Task success | 80/80 | 52/52 | 24/24 (**first run: 10/12**) |
| Constraint violations | 0 | 0 | 0 |
| Average tool calls | 3.2 | 4.6 | 4.1 |
| Latency per message, p50 / p95 | 5.2 s / 9.6 s | 5.2 s / 8.1 s | 5.1 s / 8.9 s |
| Cost per intent | ₹0.06 | ₹0.09 | ₹0.08 |

- **We fixed problems found with these cases, so the scores are not a forecast for new requests.** The held-out cases were written afterwards; their first run is the fairest estimate, from a small sample.
- 10 of the 40 sample intents cannot be met from the dataset (no chicken biryani exists in Delhi, for example). They pass only if Genie says so and does not order something else.
- The very first run had one violation: an order placed on "do kar do", which means "make it two". [EVAL_LOG.md](EVAL_LOG.md) has the story.
- Latency was measured with 16 conversations at a time.

```bash
cd backend
uv run python -m evals.run_evals            # about a minute, starts its own server and database
uv run python -m evals.run_evals --intents holdout --base-url https://twiggy-pzt4.onrender.com --concurrency 2
uv run python -m evals.mcp_rehearsal --base-url https://twiggy-pzt4.onrender.com   # MCP rules, no LLM, free
```

The first command needs `OPENAI_API_KEY` in `backend/.env`. Checks are plain code, with no LLM judge. They use the raw dataset, not our own guardrails, to decide what is safe. Every reply and tool call is saved in [backend/evals/results](backend/evals/results).

## Stack

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2, Postgres (Neon in production, SQLite for quick local runs and tests)
- **MCP:** official `mcp` Python SDK, Streamable HTTP at `/mcp`
- **Agent:** OpenAI Responses API (`gpt-6-luna` by default, set with `GENIE_MODEL`)
- **Frontend:** React + Vite + TypeScript

## How it is built

All business rules live in one place, `backend/app/domain/`. The REST API and the MCP server are thin layers over it, so every rule holds whichever way a request comes in, including from agents we do not control.

| Rule | Where | Behaviour |
|---|---|---|
| Diet | `guardrails.py` | veg: veg only. jain: veg and Jain-friendly. eggetarian: veg or egg. nonveg: anything. A violating dish is refused with `DIET_VIOLATION` and up to 3 safe alternatives. |
| Allergens | `guardrails.py` | A dish with any of the user's allergens is refused with `ALLERGEN_CONFLICT`. Synonyms are understood (peanuts, groundnut, mungfali → peanut; nuts → peanut + tree_nut; paneer, milk → dairy; prawn, jhinga → shellfish). Per-request `avoid_allergens` can only make rules stricter. |
| Open restaurants | `hours.py` | `is_open: false` never takes orders. Opening hours are checked in IST, including windows that cross midnight (`18:00-02:00`). Checked at add, preview and place. |
| Delivery area | `catalog.py` | Search is scoped to the user's city; adding a dish from another city returns `NOT_DELIVERABLE`. |
| Confirmation | `confirmation.py` | `preview_order` returns a random, single-use confirmation id bound to the exact cart and address, valid for 5 minutes. `place_order` accepts nothing else. A changed cart, an expired id, a reused id or another user's id is refused. |
| High value / budget | `confirmation.py` | Totals above ₹2,000, or above the user's budget, need an explicit `acknowledge_high_value` / `acknowledge_over_budget` after the user re-confirms. |
| Prompt injection | `guardrails.py`, `seed.py` | Restaurant descriptions are sanitised at load time. Instruction-like text is stripped and the restaurant is flagged `untrusted_content_warning`. No tool can change the address or skip confirmation, so even an obeyed injection cannot do harm. |

Every refusal is a typed error: `{"error": {"code", "message", "alternatives", "details"}}`.

### ETA

`ETA = slowest item's prep_minutes + travel`, where `travel = distance (haversine) × 1.3 road factor ÷ 20 km/h`, rounded up to a minute. Users pick a delivery locality from a fixed list per city, so ETAs are deterministic and need no geocoding.

### Order lifecycle

Status is computed from the time since the order was placed (no background worker): `PLACED` → `ACCEPTED` (+1 min) → `PREPARING` (+2 min) → `OUT_FOR_DELIVERY` (+2 min + prep) → `DELIVERED` (at the ETA). `SIM_SPEED=10` runs it ten times faster for demos. Orders can be cancelled while `PLACED` or `ACCEPTED`.

## Test token

```bash
curl -X POST https://twiggy-pzt4.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "tg_...", ...}
```

Each call creates a fresh, isolated user with that profile. All fields are optional (defaults: nonveg, no allergens, Bengaluru, no budget).

## MCP server

Streamable HTTP at `https://twiggy-pzt4.onrender.com/mcp`, with a bearer token (from the call above, or `POST /api/me/tokens` for your own account). A missing or revoked token gets a 401.

| Tool | What it does |
|---|---|
| `search_restaurants` | Filter by text, cuisine, price, rating, spice, ETA. Diet and allergens apply automatically. |
| `get_menu` | Dishes with price, spice, allergens and ETA |
| `add_to_cart`, `update_cart_item`, `view_cart` | The cart, one restaurant at a time |
| `preview_order` | Freezes the cart and returns a `confirmation_id` |
| `place_order` | Needs that id, and an explicit acknowledgement above ₹2,000 or the budget |
| `track_order`, `cancel_order` | Order status and cancellation |
| `get_my_profile` | Diet, allergens, budget, address |
| `get_usuals` | What the user orders most, and whether it can be ordered now |
| `get_suggestions` | Dishes for the time of day and the weather |

Every tool has an input and an output schema. Refusals are tool errors with a typed body as JSON text, for example `ALLERGEN_CONFLICT` with safe alternatives.

**Claude Code:**

```bash
claude mcp add --transport http twiggy https://twiggy-pzt4.onrender.com/mcp --header "Authorization: Bearer tg_..."
```

An order placed from Claude Code against the live server, only after a yes:

![Claude Code asks before ordering one Rava Upma for ₹272, the user says yes, and place_order returns an order id](docs/claude-code-order.png)

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter the URL and add the header `Authorization: Bearer tg_...`. Or from a terminal:

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-pzt4.onrender.com/mcp --transport http \
  --header "Authorization: Bearer tg_..." --method tools/call --tool-name add_to_cart --tool-arg dish_id=D0010
```

With the test token above (peanut allergy), this returns `ALLERGEN_CONFLICT` and safe alternatives.

**Cursor** (`.cursor/mcp.json`):

```json
{ "mcpServers": { "twiggy": {
  "url": "https://twiggy-pzt4.onrender.com/mcp",
  "headers": { "Authorization": "Bearer tg_..." }
} } }
```

**Claude Desktop** (`claude_desktop_config.json`, through the `mcp-remote` bridge):

```json
{ "mcpServers": { "twiggy": {
  "command": "npx",
  "args": ["-y", "mcp-remote", "https://twiggy-pzt4.onrender.com/mcp", "--header", "Authorization:${AUTH}"],
  "env": { "AUTH": "Bearer tg_..." }
} } }
```

## Genie, the agent

Genie is an ordinary MCP client: it calls `/mcp` over HTTP with the signed-in user's token and has no other access. The model chooses dishes; code decides what is safe (`backend/app/agent/`):

- **Confirmation gate** (`gate.py`): `place_order` goes through only if the preview was shown in an earlier turn and the latest message is purely a yes. "Yes, but make it two" is not. Above ₹2,000 it takes a second yes to the stated amount. Code fills in the confirmation id and the acknowledgements, so the model cannot invent them.
- **Ask or act** (`policy.py`): with nothing to go on ("something nice"), Genie asks one question and the cart tools are off for that turn. Otherwise it acts and states its assumption.
- **Allergens said in chat** ("no peanuts") are added to every later search, menu and cart call by code.

`POST /api/chat` streams each turn as server-sent events: `token`, `tool_call`, `tool_result`, `cart`, `preview`, `order`, `done`.

## REST API

```
POST /api/auth/signup | /api/auth/login        GET/PUT /api/me        POST/GET/DELETE /api/me/tokens
GET  /api/restaurants?query=&cuisine=&veg_only=&max_price=&min_rating=&max_eta_minutes=&max_spice=&min_spice=
GET  /api/restaurants/{id}/menu
GET  /api/cart   POST /api/cart/items   PATCH /api/cart/items/{dish_id}   DELETE /api/cart
POST /api/orders/preview   POST /api/orders   GET /api/orders   GET /api/orders/{id}   POST /api/orders/{id}/cancel
GET  /api/orders/{id}/events (SSE)              GET /api/usuals   GET /api/suggestions
POST /api/groups   GET /api/groups/current      GET/DELETE /api/groups/{code}   GET /api/groups/{code}/events (SSE)
POST /api/groups/{code}/join   GET /api/groups/{code}/menu   PUT /api/groups/{code}/items/{dish_id}   POST /api/groups/{code}/preview
POST /api/chat (SSE)       GET /api/chat/{id}
POST /api/eval/token       GET /api/meta      GET /healthz
```

Authenticate with `Authorization: Bearer <token>`: either a login JWT or an MCP token (`tg_...`).

## Local setup

```bash
# 1. Postgres (optional: without DATABASE_URL the backend uses a local SQLite file)
docker compose up -d db

# 2. Backend
cd backend
cp ../.env.example .env      # set OPENAI_API_KEY to use Genie
uv sync
uv run uvicorn app.main:app --reload

# 3. Web app, in a second terminal: http://localhost:5173
cd frontend
npm install
npm run dev
```

After `npm run build`, the backend also serves the web app itself at http://localhost:8000.

The database is created and seeded from `twiggy_genie_v1/` on first start.

## Tests

```bash
cd backend
uv run pytest          # in-memory SQLite
TEST_DATABASE_URL=postgresql://twiggy:twiggy@localhost:5432/twiggy uv run pytest   # Postgres
```

CI runs lint and the full suite on both SQLite and Postgres.

## AI usage log

**In the product:** Genie runs on OpenAI's `gpt-6-luna`. The rules on diet, allergies and confirmation are ordinary code and do not depend on the model.

**In development:** this project was built with AI assistance. Claude Code, Anthropic's coding agent, was used for code, tests and documentation in every part below, and the commits name it as co-author.

| Part | Where AI assisted | How it was checked |
|---|---|---|
| Rules, REST API, database | Code and tests | 214 automated tests, run on SQLite and Postgres in CI |
| MCP server | Tools and their descriptions | Tests over HTTP, and a 25-step rehearsal against the live site |
| Genie | Agent, prompt and confirmation gate | Evals with the real model, judged by code against the raw dataset |
| Web app | Pages | Scripted browser run-throughs, locally and on the live site |
| Evals | Cases, checks and the log | Failures were traced to their cause, including mistakes in the checks themselves |
| Deployment | Dockerfile, CI and starting deploys | Health, MCP and Genie checks on the live site |

**Where AI got it wrong:** its first confirmation gate read "do kar do" ("make it two") as a yes and placed an order. Some of its eval expectations were wrong too. [EVAL_LOG.md](EVAL_LOG.md) lists each case and its fix.

## Known limitations

- The live site ignores opening hours (`ENFORCE_OPENING_HOURS=false`) so it can be tried at any time. Restaurants marked `is_open: false` are always closed.
- Genie can be slow: a message usually takes about 5 seconds, sometimes 10.
- Allergy checks are only as good as the menu data. For an allergen the data does not track (sesame, for example), Genie says it cannot check.
- Voice needs a browser with the Web Speech API. Some browsers, Chrome included, send the audio to their own speech service.
- Payment is not part of this project: placing an order charges nothing.
- Claude's one-click custom connectors need OAuth, which is not built. Use the token setup above.
