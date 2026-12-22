# Twiggy Genie

A food-ordering assistant built on an MCP server. You tell Genie what you want ("something spicy and veg under ₹300, no peanuts") and it searches restaurants, builds a cart, shows you a preview and places the order only after you say yes.

The same MCP server works with any MCP client: Claude Desktop, Cursor, MCP Inspector or your own agent.

> Work in progress. Full docs, the live link and eval results will be added here.

## Stack

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2, Postgres (Neon in production)
- **MCP:** official `mcp` Python SDK, Streamable HTTP at `/mcp`
- **Agent:** OpenRouter through the OpenAI SDK
- **Frontend:** React + Vite + TypeScript

## Local setup

```bash
# 1. Postgres (optional: without DATABASE_URL the backend uses a local SQLite file)
docker compose up -d db

# 2. Backend
cd backend
cp ../.env.example .env
uv sync
uv run uvicorn app.main:app --reload
```

The database is created and seeded from `twiggy_genie_v1/` on first start.

## Tests

```bash
cd backend
uv run pytest
```
