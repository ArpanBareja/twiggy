"""The one place that talks to OpenAI (Responses API, streaming, nothing stored on their side)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from openai import AsyncOpenAI

from app.config import get_settings


class ModelFailed(Exception):
    """The model stopped without a usable answer."""


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: str


@dataclass
class ModelTurn:
    """One finished model response. `items` go back as input on the next step."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


_client: AsyncOpenAI | None = None


def _openai() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=get_settings().openai_api_key, timeout=60, max_retries=3)
    return _client


def _collect(response: Any) -> ModelTurn:
    turn = ModelTurn()
    for item in response.output:
        if item.type == "function_call":
            turn.tool_calls.append(ToolCall(item.call_id, item.name, item.arguments))
            turn.items.append(
                {
                    "type": "function_call",
                    "call_id": item.call_id,
                    "name": item.name,
                    "arguments": item.arguments,
                }
            )
        elif item.type == "reasoning" and item.encrypted_content:
            # Reasoning models need their reasoning back together with the tool outputs.
            turn.items.append(
                {
                    "type": "reasoning",
                    "id": item.id,
                    "summary": [s.model_dump() for s in item.summary],
                    "encrypted_content": item.encrypted_content,
                }
            )
        elif item.type == "message":
            text = "".join(getattr(c, "text", None) or getattr(c, "refusal", "") for c in item.content)
            turn.text += text
            turn.items.append({"role": "assistant", "content": text})
    if response.usage:
        u = response.usage
        turn.usage = {
            "input_tokens": u.input_tokens,
            "cached_input_tokens": u.input_tokens_details.cached_tokens,
            "output_tokens": u.output_tokens,
        }
    return turn


async def stream_model(
    *, instructions: str, items: list[dict[str, Any]], tools: list[dict[str, Any]], allow_tools: bool
) -> AsyncIterator[str | ModelTurn]:
    """Yield text deltas as they arrive, then the finished ModelTurn."""
    s = get_settings()
    stream = await _openai().responses.create(
        model=s.genie_model,
        instructions=instructions,
        input=items,
        tools=tools,
        tool_choice="auto" if allow_tools else "none",
        parallel_tool_calls=False,  # cart steps depend on each other
        reasoning={"effort": s.genie_reasoning_effort},
        include=["reasoning.encrypted_content"],
        store=False,
        max_output_tokens=4000,
        stream=True,
    )
    async with stream:  # closes the connection even when the caller stops early
        async for event in stream:
            if event.type in ("response.output_text.delta", "response.refusal.delta"):
                yield event.delta
            elif event.type == "response.completed":
                yield _collect(event.response)
                return
            elif event.type in ("response.failed", "response.incomplete", "error"):
                raise ModelFailed(event.type)
    raise ModelFailed("stream ended early")
