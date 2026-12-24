"""Conversations in the database, always scoped to their user."""

from typing import Any

from sqlalchemy import select

from app.db import SessionLocal
from app.domain.errors import NotFound
from app.models import Conversation

MAX_TURNS = 40
FULL_TURNS = 3  # recent turns keep their tool calls and results; older ones keep only the words


def load(user_id: str, conversation_id: str | None) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    with SessionLocal() as db:
        if conversation_id is None:
            conv = Conversation(user_id=user_id, turns=[], state={})
            db.add(conv)
            db.commit()
        else:
            conv = db.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id, Conversation.user_id == user_id
                )
            )
            if conv is None:
                raise NotFound("CONVERSATION_NOT_FOUND", "No such conversation.")
        return conv.id, list(conv.turns), dict(conv.state)


def save(conversation_id: str, turns: list[dict[str, Any]], state: dict[str, Any]) -> None:
    trimmed = [t if i >= len(turns) - FULL_TURNS else {**t, "items": []} for i, t in enumerate(turns)][
        -MAX_TURNS:
    ]
    with SessionLocal() as db:
        conv = db.get(Conversation, conversation_id)
        conv.turns = trimmed
        conv.state = state
        db.commit()


def model_history(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for t in turns:
        items.append({"role": "user", "content": t["user"]})
        items += t["items"] or [{"role": "assistant", "content": t["reply"]}]
    return items
