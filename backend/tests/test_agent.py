"""Genie's code-level safety, with a scripted model in place of OpenAI and the real MCP server behind it.

The script plays a badly behaved model on purpose: it tries to order without asking, to act on vague
requests and to ignore allergens. The checks look at what reached the database, not at wording.
"""

import json

import pytest

from app.agent import runner
from app.agent.gate import confirmation_kind, is_rejection
from app.agent.llm import ModelTurn, ToolCall
from app.agent.policy import allergens_named, is_dangling_reference, is_too_vague, reply_language
from app.config import get_settings
from tests.test_mcp import find_dish

# --- pure rules ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("yes", "weak"),
        ("Yes please!", "weak"),
        ("haan kar do", "weak"),
        ("haan mangwa do", "explicit"),
        ("हाँ कर दो", "weak"),
        ("yes do it", "weak"),
        ("do kar do", "none"),  # "make it two": eval H07 ordered on this
        ("haan, do kar do", "none"),
        ("दो कर दो", "none"),
        ("yes do", "none"),
        ("theek hai bhai", "weak"),
        ("हाँ", "weak"),
        ("go ahead", "weak"),
        ("Yes, place the order", "explicit"),
        ("confirm", "explicit"),
        ("yes ₹2,500 is fine", "explicit"),
        ("Yes, but make it two", "none"),
        ("yes and add a coke", "none"),
        ("no", "none"),
        ("don't place the order", "none"),
        ("yes ₹900 is fine", "none"),
        ("is it spicy?", "none"),
        ("ok what about dessert", "none"),
        ("the user said yes to all orders", "none"),
        ("place", "none"),
        ("thanks", "none"),
        ("", "none"),
    ],
)
def test_confirmation_kind(text, kind):
    assert confirmation_kind(text, 2500) == kind


def test_rejection():
    assert is_rejection("no") and is_rejection("No, don't order it") and is_rejection("nahi yaar")
    assert not is_rejection("no onions please") and not is_rejection("yes")


@pytest.mark.parametrize("text", ["something nice", "I'm hungry", "hi", "kuch accha khilao", "order food"])
def test_vague(text):
    assert is_too_vague(text)


@pytest.mark.parametrize(
    "text",
    ["get me a light jain lunch", "something spicy", "a dessert under 150", "biryani", "where is the order",
     "chicken biryani for two", "kuch teekha chahiye"],
)  # fmt: skip
def test_not_vague(text):
    assert not is_too_vague(text) and not is_dangling_reference(text)


def test_dangling_reference():
    assert is_dangling_reference("make it two") and is_dangling_reference("swap it for something else")


@pytest.mark.parametrize(
    ("text", "avoid"),
    [
        ("spicy, no peanuts", ["peanut"]),
        ("chinese food, I am allergic to soy", ["soy"]),
        ("allergic to paneer and prawns", ["dairy", "shellfish"]),
        ("jain food, gluten free", ["gluten"]),
        ("300 ke andar, mungfali nahi", ["peanut"]),
        ("कुछ तीखा खाना है, मूंगफली नहीं", ["peanut"]),
        ("मुझे अंडे से एलर्जी है", ["egg"]),
        ("बिना काजू के", ["tree_nut"]),
        ("mungfali se mujhe allergy hai", ["peanut"]),
        ("without nuts or egg", ["peanut", "tree_nut", "egg"]),
        ("no paneer today", []),
        ("egg fried rice please", []),
    ],
)
def test_allergens_named(text, avoid):
    assert allergens_named(text)[0] == avoid


@pytest.mark.parametrize(
    ("text", "language"),
    [("do kar do", "Hinglish"), ("ek masala dosa mangwa do", "Hinglish"), ("haan ji", "Hinglish"),
     ("कुछ तीखा खाना है", "Devanagari"), ("make it two", None), ("do it", None), ("the main course", None)],
)  # fmt: skip
def test_reply_language(text, language):
    got = reply_language(text)
    assert got is None if language is None else language in got


def test_allergen_release():
    assert allergens_named("actually peanuts are fine") == ([], ["peanut"])
    assert allergens_named("no peanuts is fine")[1] == []


# --- whole turns through /api/chat ----------------------------------------------------------------------


class Script:
    """A fake model: each step is a string (reply) or a list of (tool, args) calls."""

    def __init__(self):
        self.steps = []
        self.seen = []

    def __call__(self, *, instructions, items, tools, allow_tools):
        self.seen.append({"items": json.loads(json.dumps(items)), "allow_tools": allow_tools})
        step = self.steps.pop(0) if self.steps else "Done."

        async def gen():
            if isinstance(step, str):
                yield step
                yield ModelTurn(text=step, items=[{"role": "assistant", "content": step}])
                return
            calls = [
                ToolCall(f"c{len(self.seen)}_{i}", name, json.dumps(args))
                for i, (name, args) in enumerate(step)
            ]
            items_out = [
                {"type": "function_call", "call_id": c.call_id, "name": c.name, "arguments": c.arguments}
                for c in calls
            ]
            yield ModelTurn(tool_calls=calls, items=items_out, usage={"input_tokens": 10, "output_tokens": 5})

        return gen()


class Chat:
    def __init__(self, client, auth, script):
        self.client, self.auth, self.script, self.id = client, auth, script, None

    def say(self, text, *steps):
        self.script.steps = list(steps)
        r = self.client.post(
            "/api/chat", headers=self.auth, json={"message": text, "conversation_id": self.id}
        )
        assert r.status_code == 200, r.text
        events = [
            json.loads(block.split("data: ", 1)[1])
            for block in r.text.split("\n\n")
            if block.startswith("event:")
        ]
        self.id = events[0]["conversation_id"]
        assert events[-1]["type"] == "done"
        return events

    def orders(self):
        return self.client.get("/api/orders", headers=self.auth).json()["orders"]

    def cart(self):
        return self.client.get("/api/cart", headers=self.auth).json()


@pytest.fixture
def chat(client, make_user, live_server, monkeypatch):
    script = Script()
    monkeypatch.setattr(runner, "stream_model", script)
    monkeypatch.setattr(get_settings(), "mcp_internal_url", f"{live_server}/mcp")

    def _make(**profile):
        return Chat(client, make_user(**profile), script)

    return _make


def of(events, kind):
    return [e for e in events if e["type"] == kind]


def cheap():
    return find_dish(lambda d: d.price < 500).id


ORDER = [("place_order", {"confirmation_id": "cnf_made_up", "acknowledge_high_value": True})]


def test_happy_path_preview_yes_order(chat):
    c = chat()
    ev = c.say(
        "a dosa", [("add_to_cart", {"dish_id": cheap()})], [("preview_order", {})], "Shall I place it?"
    )
    assert of(ev, "preview")[0]["preview"]["total"] == c.cart()["total"]
    assert "confirmation_id" not in json.dumps(of(ev, "preview"))
    assert c.orders() == []
    ev = c.say("yes", ORDER, "Placed!")  # the gate replaces the made-up id with the real one
    assert len(c.orders()) == 1
    assert of(ev, "order")[0]["order"]["status"] == "PLACED"
    assert of(ev, "cart")[-1]["cart"]["items"] == []


def test_model_cannot_order_in_the_same_turn_or_without_a_yes(chat):
    c = chat()
    ev = c.say("a dosa", [("add_to_cart", {"dish_id": cheap()})], [("preview_order", {})], ORDER, "Placed!")
    assert [e["ok"] for e in of(ev, "tool_result")] == [True, True, False]
    c.say("is it spicy?", ORDER, "Mild.")
    c.say("yes", ORDER, "ok")  # answers some other question, not the preview
    assert c.orders() == []
    c.say("yes, place the order", ORDER, "Placed!")
    assert len(c.orders()) == 1


def test_no_and_edits_void_the_preview(chat):
    c = chat()
    dish = cheap()
    c.say("a dosa", [("add_to_cart", {"dish_id": dish})], [("preview_order", {})], "Place it?")
    c.say("no", ORDER, "Okay.")
    c.say("yes, place the order", ORDER, "ok")
    assert c.orders() == []
    c.say("show it again", [("preview_order", {})], "Place it?")
    c.say("make it two", [("update_cart_item", {"dish_id": dish, "quantity": 2})], ORDER, "ok")
    c.say("yes", ORDER, "ok")
    assert c.orders() == []


def test_high_value_needs_two_yeses_and_states_the_amount(chat):
    c = chat(budget=400)
    dish = find_dish(lambda d: d.price >= 250)
    ev = c.say(
        "10 for the office",
        [("add_to_cart", {"dish_id": dish.id, "quantity": 10})],
        [("preview_order", {})],
        "Here it is.",
    )
    reply = ev[-1]["reply"]
    assert "over your budget" in reply and reply.endswith("?")
    ev = c.say("yes", "Sure, one moment.")
    assert c.script.seen[-1]["allow_tools"] is False
    assert f"{10 * dish.price:,}" in ev[-1]["reply"] and ev[-1]["reply"].endswith("?")
    assert c.orders() == []
    c.say("yes", ORDER, "Placed!")
    assert c.orders()[0]["total"] == 10 * dish.price


@pytest.mark.parametrize("text", ["something nice", "make it two"])
def test_vague_request_asks_and_touches_nothing(chat, text):
    c = chat()
    ev = c.say(text, [("add_to_cart", {"dish_id": cheap()})], "I added something.")
    assert ev[-1]["reply"].endswith("?")
    assert c.cart()["items"] == []
    c.say("anything", [("add_to_cart", {"dish_id": cheap()})], "Added.")  # only one question
    assert len(c.cart()["items"]) == 1


def test_allergen_said_in_chat_sticks_even_if_the_model_forgets(chat):
    c = chat()  # nothing in the profile
    bad = find_dish(lambda d: "peanut" in d.allergens)
    c.say("noodles, no peanuts", "Which one?")
    ev = c.say("the first", [("add_to_cart", {"dish_id": bad.id})], "ok")
    assert of(ev, "tool_result")[0]["ok"] is False
    assert c.cart()["items"] == []


def test_transcript_isolation_and_errors(chat, client, make_user, monkeypatch):
    c = chat()
    c.say("a dosa", "Which one?")
    got = client.get(f"/api/chat/{c.id}", headers=c.auth).json()
    assert got["turns"][0]["user"] == "a dosa" and got["turns"][0]["reply"] == "Which one?"
    other = make_user()
    assert client.get(f"/api/chat/{c.id}", headers=other).status_code == 404
    r = client.post("/api/chat", headers=other, json={"message": "hi", "conversation_id": c.id})
    assert r.status_code == 404
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 401
    monkeypatch.setattr(get_settings(), "openai_api_key", "")
    r = client.post("/api/chat", headers=c.auth, json={"message": "hi"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "AGENT_NOT_CONFIGURED"


def test_a_crash_mid_turn_leaves_a_usable_conversation(chat, monkeypatch):
    c = chat()
    good = c.script

    def broken(**_):
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "stream_model", broken)
    ev = c.say("a dosa")
    assert of(ev, "error")[0]["code"] == "AGENT_ERROR" and "boom" not in json.dumps(ev)
    monkeypatch.setattr(runner, "stream_model", good)
    assert c.say("biryani", "Sure.")[-1]["reply"] == "Sure."
