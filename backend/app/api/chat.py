"""Chat with Genie over server-sent events."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from app.agent import store
from app.agent.runner import run_turn
from app.auth.deps import Unauthorized, bearer_scheme, bearer_token, resolve_user
from app.config import get_settings
from app.db import SessionLocal
from app.domain.errors import Conflict, DomainError
from app.limiter import limiter

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["genie"])

_running: set[asyncio.Task] = set()
_busy: set[str] = set()  # conversations with a turn in progress (the app runs as one process)
KEEPALIVE_SECONDS = 15
TURN_TIMEOUT_SECONDS = 180


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None


@dataclass
class Caller:
    user_id: str
    token: str


def caller(request: Request, _creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)) -> Caller:
    """Like current_user, but gives its database connection back before the long stream starts."""
    token = bearer_token(request)
    with SessionLocal() as db:
        user = resolve_user(db, token)
        if user is None or token is None:
            raise Unauthorized("UNAUTHORIZED", "Missing or invalid bearer token.")
        return Caller(user.id, token)


def _sse(event: dict[str, Any]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("")
@limiter.limit(lambda: get_settings().chat_rate_limit)
async def chat(request: Request, body: ChatIn, who: Caller = Depends(caller)):
    """Send a message and stream the turn as events (see app/agent/runner.py)."""
    if not get_settings().openai_api_key:
        raise DomainError(
            "AGENT_NOT_CONFIGURED", "Genie is offline: OPENAI_API_KEY is not set.", http_status=503
        )
    if body.conversation_id:
        await asyncio.to_thread(store.load, who.user_id, body.conversation_id)  # 404 before streaming
        if body.conversation_id in _busy:
            raise Conflict("CONVERSATION_BUSY", "Genie is still answering the previous message.")
        _busy.add(body.conversation_id)

    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def work() -> None:
        try:
            async with asyncio.timeout(TURN_TIMEOUT_SECONDS):
                await run_turn(
                    user_id=who.user_id,
                    token=who.token,
                    text=body.message.strip(),
                    conversation_id=body.conversation_id,
                    emit=queue.put_nowait,
                )
        except Exception:
            log.exception("Chat turn crashed")
            queue.put_nowait({"type": "error", "code": "AGENT_ERROR", "message": "Something went wrong."})
        finally:
            _busy.discard(body.conversation_id or "")
            queue.put_nowait(None)

    # A separate task, so a turn finishes and is saved even if the browser disconnects half-way.
    task = asyncio.create_task(work())
    _running.add(task)
    task.add_done_callback(_running.discard)

    async def events() -> AsyncIterator[str]:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event is None:
                return
            yield _sse(event)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{conversation_id}")
def transcript(conversation_id: str, who: Caller = Depends(caller)):
    """The conversation so far, for reloading the chat page."""
    conv_id, turns, _ = store.load(who.user_id, conversation_id)
    keys = ("user", "reply", "trace", "preview", "order")
    return {"conversation_id": conv_id, "turns": [{k: t.get(k) for k in keys} for t in turns]}
