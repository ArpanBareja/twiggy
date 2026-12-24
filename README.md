# Twiggy Genie

A food-ordering assistant built on an MCP server. You tell Genie what you want ("something spicy and veg under ₹300, no peanuts") and it searches restaurants, builds a cart, shows you a preview and places the order only after you say yes.

The same MCP server works with any MCP client: Claude Desktop, Cursor, MCP Inspector or your own agent.

**Live:** https://twiggy-pzt4.onrender.com (API docs at [/docs](https://twiggy-pzt4.onrender.com/docs))

> Work in progress. Eval results, live order tracking and the bonus features are coming next.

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

Every tool has an input and an output schema. Refusals are tool errors with a typed body, for example `ALLERGEN_CONFLICT` with safe alternatives.

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter the URL and add the header `Authorization: Bearer tg_...`.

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
