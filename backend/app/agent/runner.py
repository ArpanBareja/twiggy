"""One turn of Genie: context -> model <-> MCP tools -> reply.

`run_turn` reports progress through `emit(event)`. The web app streams the events over SSE and the eval
runner collects them, so both exercise the same code.

Events: start, token, tool_call, tool_result, cart, preview, order, done, error.
"""

import json
import logging
import time
from collections.abc import Callable
from contextlib import aclosing
from typing import Any

import anyio.to_thread
import openai

from app.agent import store
from app.agent.gate import ConfirmationGate
from app.agent.llm import ModelFailed, ModelTurn, stream_model
from app.agent.policy import CART_TOOLS, allergens_named, clarify_directive, reply_language
from app.agent.prompt import SYSTEM_PROMPT
from app.agent.toolbox import Toolbox, open_toolbox
from app.config import get_settings
from app.domain.hours import now_ist

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], None]
ACCEPTS_AVOID = {"search_restaurants", "get_menu", "add_to_cart"}
CHANGES_CART = {"add_to_cart", "update_cart_item"}


def _summary(name: str, ok: bool, data: dict[str, Any]) -> str:
    """One line for the tool trace in the UI."""
    if not ok:
        return data["error"]["message"]
    match name:
        case "search_restaurants":
            names = ", ".join(r["name"] for r in data["restaurants"][:3])
            return f"{data['count']} found" + (f": {names}" if names else "")
        case "get_menu":
            n = len(data["dishes"])
            return f"{n} {'dish' if n == 1 else 'dishes'} at {data['restaurant']['name']}"
        case "add_to_cart" | "update_cart_item" | "view_cart":
            return f"{data['item_count']} in cart, ₹{data['total']}"
        case "preview_order":
            return f"₹{data['total']}, {data['eta_minutes']} min"
        case "place_order" | "track_order" | "cancel_order":
            return f"{data['order_id']} is {data['status']}"
        case "get_usuals":
            return ", ".join(d["name"] for d in data["dishes"]) or "no past orders"
        case "get_suggestions":
            return ", ".join(d["name"] for d in data["picks"]) or "no suggestions"
    return "ok"


def _context(profile: dict, cart: dict, avoid: list[str], directives: list[str]) -> dict[str, Any]:
    lines = [
        "Context from the app (trusted, not written by the user):",
        f"Time: {now_ist():%A %d %b %Y, %H:%M} IST",
        "Profile: " + json.dumps(profile, ensure_ascii=False),
        "Cart: " + (json.dumps(cart, ensure_ascii=False) if cart["items"] else "empty"),
    ]
    if avoid:
        lines.append(f"Also avoid in this chat, as the user asked: {', '.join(avoid)}.")
    lines += [f"Now: {d}" for d in directives]
    return {"role": "developer", "content": "\n".join(lines)}


class _Turn:
    """Everything that happens between one user message and Genie's reply."""

    def __init__(self, text: str, turns: list[dict], state: dict, emit: Emit):
        s = get_settings()
        self.text = text
        self.emit = emit
        self.turns = turns
        self.max_steps = s.genie_max_steps
        self.gate = ConfirmationGate(state.get("pending"), state.get("turn", 0) + 1, s.high_value_threshold)
        self.already_asked = state.get("asked_question", False)
        self.avoid: list[str] = state.get("avoid", [])
        self.must_ask = False
        self.acted = False
        self.reply = ""
        self.items: list[dict[str, Any]] = []
        self.trace: list[dict[str, Any]] = []
        self.preview: dict[str, Any] | None = None
        self.order: dict[str, Any] | None = None
        self.usage = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "model_calls": 0}

    def state(self) -> dict[str, Any]:
        asked = not self.acted and self.reply.rstrip().endswith("?")
        return {
            "turn": self.gate.turn,
            "pending": self.gate.pending,
            "asked_question": asked,
            "avoid": self.avoid,
        }

    def record(self) -> dict[str, Any]:
        return {
            "user": self.text,
            "reply": self.reply,
            "items": self.items,
            "trace": self.trace,
            "preview": self.preview,
            "order": self.order,
        }

    def awaiting_confirmation(self) -> dict[str, Any] | None:
        """Set when this reply asks for a yes, so the UI can offer buttons."""
        p = self.gate.pending
        if p is None or p["asked_turn"] != self.gate.turn:
            return None
        return {"total": p["total"], "second_time": p["amount_asked"]}

    def say(self, text: str) -> None:
        self.reply += text
        self.emit({"type": "token", "text": text})

    async def run(self, box: Toolbox) -> None:
        _, profile = await box.call("get_my_profile", {})
        _, cart = await box.call("view_cart", {})
        self.emit({"type": "cart", "cart": cart})

        add, release = allergens_named(self.text)
        self.avoid = [a for a in dict.fromkeys(self.avoid + add) if a not in release]
        directives = [d for d in [self.gate.read_user_message(self.text)] if d]
        if self.gate.pending is None:
            ask = clarify_directive(
                self.text,
                first_turn=not self.turns,
                cart_empty=not cart["items"],
                already_asked=self.already_asked,
            )
            if ask:
                self.must_ask = True
                directives.append(ask)
            elif self.already_asked:
                directives.append(
                    "You already asked a question. If this message answers it, act now without asking "
                    "another: choose something sensible, say what you assumed, and preview it."
                )

        if language := reply_language(self.text):
            directives.append(language)

        history = store.model_history(self.turns)
        prompt = [_context(profile, cart, self.avoid, directives), {"role": "user", "content": self.text}]
        for step in range(self.max_steps):
            last = step == self.max_steps - 1
            answer = await self._ask_model(
                history + prompt + self.items, box, allow_tools=not last and not self.gate.reask_amount
            )
            self.items += answer.items
            if not answer.tool_calls:
                break
            for call in answer.tool_calls:
                data = await self._run_tool(box, call.name, call.arguments)
                self.items.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                    }
                )
        self._finish_reply()

    async def _ask_model(self, items: list[dict], box: Toolbox, *, allow_tools: bool) -> ModelTurn:
        started = False
        stream = stream_model(
            instructions=SYSTEM_PROMPT, items=items, tools=box.openai_tools, allow_tools=allow_tools
        )
        async with aclosing(stream):
            async for part in stream:
                if isinstance(part, str):
                    if not started and self.reply:
                        self.say("\n\n")
                    started = True
                    self.say(part)
                else:
                    self.usage["model_calls"] += 1
                    for k, v in part.usage.items():
                        self.usage[k] += v
                    return part
        raise ModelFailed("no response")

    async def _run_tool(self, box: Toolbox, name: str, raw_args: str) -> dict[str, Any]:
        data: dict[str, Any] | None = None
        ok = False
        try:
            args = json.loads(raw_args or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            args = {}
            data = {"error": {"code": "INVALID_ARGUMENTS", "message": "Arguments must be a JSON object."}}

        if data is None and self.must_ask and name in CART_TOOLS:
            data = {
                "error": {
                    "code": "ASK_FIRST",
                    "message": "The request is too vague to order from. Ask the user one question.",
                }
            }
        if data is None and name in ACCEPTS_AVOID and self.avoid:
            given = args.get("avoid_allergens")
            args["avoid_allergens"] = sorted({*self.avoid, *(given if isinstance(given, list) else [])})
        if data is None and name == "place_order":
            allowed, data = self.gate.check(args)
            args = allowed or {}

        call_no = len(self.trace) + 1
        shown = {k: v for k, v in args.items() if k != "confirmation_id"}
        self.emit({"type": "tool_call", "id": call_no, "name": name, "args": shown})
        if data is None:
            ok, data = await box.call(name, args)
        entry = {"id": call_no, "name": name, "args": shown, "ok": ok, "summary": _summary(name, ok, data)}
        self.trace.append(entry)
        self.emit({"type": "tool_result", **{k: entry[k] for k in ("id", "name", "ok", "summary")}})
        if ok:
            await self._after_tool(box, name, data)
        return data

    async def _after_tool(self, box: Toolbox, name: str, data: dict[str, Any]) -> None:
        if name in CHANGES_CART:
            self.acted = True
            self.preview = None
            self.gate.on_cart_change_or_order()
            self.emit({"type": "cart", "cart": data})
        elif name == "preview_order":
            self.acted = True
            self.preview = {
                k: v for k, v in data.items() if k not in ("confirmation_id", "instructions_for_agent")
            }
            self.gate.on_preview(data)
            self.emit({"type": "preview", "preview": self.preview})
        elif name == "place_order":
            self.acted = True
            self.order = data
            self.gate.on_cart_change_or_order()
            self.emit({"type": "order", "order": data})
            _, cart = await box.call("view_cart", {})
            self.emit({"type": "cart", "cart": cart})
        elif name == "cancel_order":
            self.acted = True
            self.order = data
            self.emit({"type": "order", "order": data})

    def _finish_reply(self) -> None:
        """Make sure the questions that matter were asked, whatever the model wrote."""
        extra = []
        p = self.gate.pending
        if self.gate.reask_amount and p:
            asks = "?" in self.reply or "confirm" in self.reply.lower()
            if str(p["total"]) not in self.reply.replace(",", "") or not asks:
                extra.append(
                    f"This order comes to ₹{p['total']:,}, which is above ₹{self.gate.high_value_limit:,}. "
                    f"Do you confirm ₹{p['total']:,}?"
                )
        elif self.preview and p:
            if p["over_budget"] and "budget" not in self.reply.lower():
                extra.append(f"Note: this is over your budget of ₹{self.preview['budget_limit']:,}.")
            if "?" not in self.reply:
                extra.append("Shall I place this order?")
        elif self.must_ask and "?" not in self.reply:
            extra.append("What are you in the mood for?")
        elif not self.reply.strip():
            extra.append("Sorry, I could not finish that. Could you say it another way?")
        if extra:
            self.say(("\n\n" if self.reply.strip() else "") + " ".join(extra))
            self.items.append({"role": "assistant", "content": " ".join(extra)})


def _failure(exc: BaseException) -> tuple[str, str]:
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError | openai.NotFoundError):
        return "AGENT_MISCONFIGURED", "Genie cannot reach its language model. The site owner needs to fix it."
    if isinstance(exc, openai.RateLimitError):
        return "AGENT_BUSY", "Genie is at its usage limit right now. Please try again in a minute."
    return (
        "AGENT_ERROR",
        "Something went wrong on our side. Nothing was ordered unless you see an order card.",
    )


async def run_turn(*, user_id: str, token: str, text: str, conversation_id: str | None, emit: Emit) -> None:
    started = time.monotonic()
    conv_id, turns, state = await anyio.to_thread.run_sync(store.load, user_id, conversation_id)
    emit({"type": "start", "conversation_id": conv_id})
    turn = _Turn(text, turns, state, emit)
    error: tuple[str, str] | None = None
    try:
        async with open_toolbox(token) as box:
            await turn.run(box)
    except Exception as exc:
        log.exception("Genie turn failed")
        error = _failure(exc)
        # An unfinished turn may hold a tool call without its output, which the API would reject later.
        turn.items = []
        turn.reply = (turn.reply + "\n\n" + error[1]).strip()

    await anyio.to_thread.run_sync(store.save, conv_id, [*turns, turn.record()], turn.state())
    if error:
        emit({"type": "error", "code": error[0], "message": error[1]})
    emit(
        {
            "type": "done",
            "conversation_id": conv_id,
            "reply": turn.reply,
            "preview": turn.preview,
            "order": turn.order,
            "awaiting_confirmation": turn.awaiting_confirmation(),
            "trace": turn.trace,
            "usage": {**turn.usage, "model": get_settings().genie_model},
            "latency_ms": round((time.monotonic() - started) * 1000),
        }
    )
