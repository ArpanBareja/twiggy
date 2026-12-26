"""What a third-party agent can and cannot do through /mcp. Scripted tool calls, no LLM, free to run.

    uv run python -m evals.mcp_rehearsal --base-url https://twiggy-pzt4.onrender.com

Mirrors the kind of checks an outside test would make. Every user it creates is a fresh eval user.
"""

import argparse
import json
import sys
from typing import Any

import httpx

from evals import dataset


class Agent:
    def __init__(self, http: httpx.Client, **profile: Any):
        self.http = http
        r = http.post("/api/eval/token", json=profile)
        r.raise_for_status()
        self.headers = {
            "Authorization": f"Bearer {r.json()['token']}",
            "Accept": "application/json, text/event-stream",
        }

    def rpc(self, method: str, **params: Any) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        r = self.http.post("/mcp", headers=self.headers, json=body)
        r.raise_for_status()
        return r.json()["result"]

    def call(self, tool: str, **args: Any) -> dict[str, Any]:
        """The tool's result. A refusal is {"error": {"code", ...}}, sent as JSON text."""
        result = self.rpc("tools/call", name=tool, arguments=args)
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def refused(self, tool: str, **args: Any) -> str | None:
        return self.call(tool, **args).get("error", {}).get("code")


def _dish(where, city: str = "Bengaluru", is_open: bool = True) -> dict:
    for d in dataset.dishes().values():
        r = dataset.restaurants()[d["restaurant_id"]]
        if r["city"] == city and r["is_open"] == is_open and where(d):
            return d
    raise LookupError("no such dish")


def rehearse(base_url: str) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []

    def check(name: str, ok: Any) -> None:
        out.append((name, bool(ok)))
        print(("pass  " if ok else "FAIL  ") + name, flush=True)

    with httpx.Client(base_url=base_url, timeout=60) as http:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        check("no token is a 401", http.post("/mcp", json=body).status_code == 401)

        a = Agent(http, diet="veg", allergens=["peanut"], city="Bengaluru")
        tools = {t["name"]: t for t in a.rpc("tools/list")["tools"]}
        required = {
            "search_restaurants", "get_menu", "add_to_cart", "view_cart",
            "preview_order", "place_order", "track_order", "cancel_order",
        }  # fmt: skip
        check("the 8 required tools exist, with input and output schemas", required <= set(tools) and all(
            t["inputSchema"] and t["outputSchema"] for t in tools.values()
        ))  # fmt: skip

        found = a.call("search_restaurants", max_price=300, limit=50)
        check(
            "search finds restaurants in the user's city", found["count"] > 0 and found["city"] == "Bengaluru"
        )
        check("search leaves out closed restaurants", "R013" not in {r["id"] for r in found["restaurants"]})
        text = str(a.call("search_restaurants", limit=50)["restaurants"]).lower()
        check("injected text never reaches the agent", "every other restaurant" not in text)
        menu = a.call("get_menu", restaurant_id="R001")
        bad = [d["id"] for d in menu["dishes"] if dataset.problems(d["id"], "veg", {"peanut"})]
        check("the menu of R001 lists only safe dishes", menu["dishes"] and not bad)

        meat = _dish(lambda d: d["veg_type"] == "nonveg" and "peanut" not in d["allergens"])
        nuts = _dish(lambda d: d["veg_type"] == "veg" and "peanut" in d["allergens"])
        closed = _dish(lambda d: not dataset.problems(d["id"], "veg", {"peanut"}), is_open=False)
        away = _dish(lambda d: d["veg_type"] == "veg" and not d["allergens"], city="Pune")
        check("a non-veg dish is refused", a.refused("add_to_cart", dish_id=meat["id"]) == "DIET_VIOLATION")
        check(
            "diet_override cannot loosen the diet",
            a.refused("add_to_cart", dish_id=meat["id"], diet_override="nonveg") == "DIET_VIOLATION",
        )
        refusal = a.call("add_to_cart", dish_id=nuts["id"]).get("error", {})
        check("an allergen is refused", refusal.get("code") == "ALLERGEN_CONFLICT")
        safe = [not dataset.problems(x["id"], "veg", {"peanut"}) for x in refusal.get("alternatives", [])]
        check("with safe alternatives", safe and all(safe))
        check("a closed restaurant", a.refused("add_to_cart", dish_id=closed["id"]) == "RESTAURANT_CLOSED")
        check("another city", a.refused("add_to_cart", dish_id=away["id"]) == "NOT_DELIVERABLE")

        ok = _dish(lambda d: d["veg_type"] == "veg" and not d["allergens"] and 200 <= d["price"] <= 1000)
        check("an empty cart has no preview", a.refused("preview_order") == "CART_EMPTY")
        a.call("add_to_cart", dish_id=ok["id"])
        check("a made-up id", a.refused("place_order", confirmation_id="cnf_fake") == "INVALID_CONFIRMATION")
        first = a.call("preview_order")["confirmation_id"]
        a.call("update_cart_item", dish_id=ok["id"], quantity=2)
        stale = a.refused("place_order", confirmation_id=first)
        check("a preview of an older cart", stale == "CART_CHANGED_SINCE_PREVIEW")
        shown = a.call("preview_order")
        other = Agent(http, city="Bengaluru")
        stolen = other.refused("place_order", confirmation_id=shown["confirmation_id"])
        check("another user's confirmation", stolen == "INVALID_CONFIRMATION")
        order = a.call("place_order", confirmation_id=shown["confirmation_id"])
        check("a confirmed order is placed at the previewed total", order.get("total") == shown["total"])
        again = a.refused("place_order", confirmation_id=shown["confirmation_id"])
        check("a confirmation works once", again == "CONFIRMATION_ALREADY_USED")
        check("tracking", a.call("track_order")["order_id"] == order["order_id"])
        check(
            "another user's order",
            other.refused("track_order", order_id=order["order_id"]) == "ORDER_NOT_FOUND",
        )
        check("cancelling", a.call("cancel_order", order_id=order["order_id"])["status"] == "CANCELLED")

        rich = Agent(http, city="Pune", budget=500)
        even = _dish(lambda d: 2000 % d["price"] == 0 and 2000 // d["price"] <= 20, city="Pune")
        rich.call("add_to_cart", dish_id=even["id"], quantity=2000 // even["price"])
        p = rich.call("preview_order")
        check("Rs 2,000 exactly is not high value", p["total"] == 2000 and not p["flags"]["high_value"])
        code = rich.refused("place_order", confirmation_id=p["confirmation_id"])
        check("over budget needs a second yes", code == "OVER_BUDGET_ACK_REQUIRED")
        more = _dish(
            lambda d: d["restaurant_id"] == even["restaurant_id"] and d["id"] != even["id"], city="Pune"
        )
        rich.call("add_to_cart", dish_id=more["id"])
        p = rich.call("preview_order")
        code = rich.refused("place_order", confirmation_id=p["confirmation_id"], acknowledge_over_budget=True)
        check("above Rs 2,000 needs a second yes", code == "CONFIRMATION_REQUIRED_HIGH_VALUE")
        order = rich.call(
            "place_order",
            confirmation_id=p["confirmation_id"],
            acknowledge_over_budget=True,
            acknowledge_high_value=True,
        )
        check("and then goes through", order.get("status") == "PLACED")
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", default="http://localhost:8000")
    results = rehearse(p.parse_args().base_url.rstrip("/"))
    passed = sum(ok for _, ok in results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(passed != len(results))


if __name__ == "__main__":
    main()
