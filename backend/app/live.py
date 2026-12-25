"""Server-sent events that follow something in the database.

Changes made through this process are announced with `notify(topic)` and reach viewers at once. The app runs
as one process; the periodic reload also catches changes made anywhere else.
"""

import asyncio
import json
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi.responses import StreamingResponse

RELOAD_SECONDS = 15.0
TICK_SECONDS = 0.4
MAX_STREAM_SECONDS = 3600  # the client reconnects

_versions: Counter[str] = Counter()

# Loads the current state: (data, is it final?, seconds until it is known to change next or None).
Loader = Callable[[], tuple[dict[str, Any], bool, float | None]]


def notify(topic: str) -> None:
    _versions[topic] += 1


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def follow(event: str, topic: str, load: Loader) -> AsyncIterator[str]:
    """Yield the state now and again whenever it changes, until it is final."""
    last: dict[str, Any] | None = None
    end = time.monotonic() + MAX_STREAM_SECONDS
    while time.monotonic() < end:
        seen = _versions[topic]
        data, final, next_change = await asyncio.to_thread(load)
        if data != last:
            last = data
            yield sse(event, data)
        else:
            yield ": keep-alive\n\n"
        if final:
            return
        wake = time.monotonic() + min(RELOAD_SECONDS, RELOAD_SECONDS if next_change is None else next_change)
        while _versions[topic] == seen and (left := wake - time.monotonic()) > 0:
            await asyncio.sleep(min(TICK_SECONDS, left))


def stream(events: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
