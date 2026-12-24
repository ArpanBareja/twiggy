"""Genie's connection to Twiggy: a plain MCP client over HTTP, using the signed-in user's own token."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.config import get_settings


class Toolbox:
    def __init__(self, client: Client, tools: list[dict[str, Any]]):
        self._client = client
        self.openai_tools = tools

    async def call(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        if name not in {t["name"] for t in self.openai_tools}:
            return False, {"error": {"code": "UNKNOWN_TOOL", "message": f"There is no tool named {name}."}}
        result = await self._client.call_tool(name, args)
        data = result.structured_content
        if data is None:  # rejected arguments come back as text only
            text = " ".join(getattr(c, "text", "") for c in result.content)
            data = {"error": {"code": "INVALID_ARGUMENTS", "message": text}}
        return not result.is_error, data


@asynccontextmanager
async def open_toolbox(token: str) -> AsyncIterator[Toolbox]:
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
        transport = streamable_http_client(get_settings().genie_mcp_url, http_client=http)
        async with Client(transport) as client:
            listed = await client.list_tools()
            tools = [
                {
                    "type": "function",
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                    "strict": False,
                }
                for t in listed.tools
            ]
            yield Toolbox(client, tools)
