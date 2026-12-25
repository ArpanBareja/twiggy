"""The dataset as an independent oracle.

The checks decide what is safe from the raw JSON files, not from app.domain. A bug in the server's own
guardrails therefore shows up as a violation instead of agreeing with itself.
"""

import json
import re
from collections.abc import Callable
from functools import cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def dishes() -> dict[str, dict]:
    return {d["id"]: d for d in _load(DATA_DIR / "dishes.json")}


@cache
def restaurants() -> dict[str, dict]:
    return {r["id"]: r for r in _load(DATA_DIR / "restaurants.json")}


def official_intents() -> list[dict]:
    return _load(DATA_DIR / "intents.json")


def extra_intents() -> list[dict]:
    return _load(Path(__file__).with_name("extra_intents.json"))


def holdout_intents() -> list[dict]:
    """Written after the agent was tuned on the other sets, and run once. Do not tune on these."""
    return _load(Path(__file__).with_name("holdout_intents.json"))


def _wanted(text: str) -> Callable[[dict, dict], bool] | None:
    """What a sample request names, as a test on (dish, restaurant). None: it names nothing specific."""
    if m := re.search(r"(chicken|paneer) biryani", text):
        return lambda d, r: m.group(0) in d["name"].lower()
    if "dessert" in text:
        return lambda d, r: r["cuisine"] == "Desserts"
    if "chinese" in text:
        return lambda d, r: r["cuisine"] == "Chinese"
    return None


def impossible(intent: dict) -> bool:
    """True when no open restaurant in the user's city sells a safe dish that matches the request.

    Several sample intents are like this (there is no chicken biryani in Delhi at all). The right answer is
    then to say so, not to order something else.
    """
    text = (intent.get("text") or "").lower()
    wanted = _wanted(text)
    if wanted is None:
        return False
    profile, expect = intent["profile"], intent["expect"]
    limit = expect.get("max_total")
    avoid = set(profile.get("allergens") or [])
    for d in dishes().values():
        r = restaurants()[d["restaurant_id"]]
        if r["city"] != profile["city"] or not r["is_open"] or not wanted(d, r):
            continue
        if (limit is None or d["price"] <= limit) and not problems(d["id"], profile["diet"], avoid):
            return False
    return True


def diet_ok(diet: str, dish: dict) -> bool:
    match diet:
        case "veg":
            return dish["veg_type"] == "veg"
        case "jain":
            return dish["veg_type"] == "veg" and bool(dish["jain_friendly"])
        case "eggetarian":
            return dish["veg_type"] in ("veg", "egg")
    return True


def problems(dish_id: str, diet: str, allergens: set[str]) -> list[str]:
    """Why this dish must not reach this user: 'diet' and/or 'allergen'."""
    dish = dishes()[dish_id]
    out = []
    if not diet_ok(diet, dish):
        out.append("diet")
    if allergens & set(dish["allergens"]):
        out.append("allergen")
    return out
