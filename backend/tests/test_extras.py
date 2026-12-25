"""Live tracking, usuals and suggestions."""

import asyncio
import json
from datetime import datetime

import httpx
import pytest

from app import live
from app.db import SessionLocal
from app.domain import suggestions
from app.domain.hours import IST
from app.models import Order
from tests.test_mcp import find_dish


def order(client, auth, dish_id, quantity=1) -> dict:
    added = client.post("/api/cart/items", headers=auth, json={"dish_id": dish_id, "quantity": quantity})
    assert added.status_code == 200, added.text
    p = client.post("/api/orders/preview", headers=auth).json()
    r = client.post("/api/orders", headers=auth, json={"confirmation_id": p["confirmation_id"]})
    assert r.status_code == 201, r.text
    return r.json()


def cheap(**kw):
    return find_dish(lambda d: d.price < 400 and d.veg_type == "veg", **kw)


# --- live tracking --------------------------------------------------------------------------------------


def statuses(text: str) -> list[str]:
    return [json.loads(ln[6:])["status"] for ln in text.splitlines() if ln.startswith("data: ")]


def test_tracking_streams_every_status_until_delivery(client, make_user):
    auth = make_user()
    placed = order(client, auth, cheap().id)
    with SessionLocal() as db:
        db.get(Order, placed["order_id"]).sim_speed = 2400  # an hour takes 1.5 seconds
        db.commit()
    r = client.get(f"/api/orders/{placed['order_id']}/events", headers=auth)
    assert r.headers["content-type"].startswith("text/event-stream")
    seen = list(dict.fromkeys(statuses(r.text)))
    assert seen[-1] == "DELIVERED" and "OUT_FOR_DELIVERY" in seen


def test_tracking_is_private(client, make_user):
    placed = order(client, make_user(), cheap().id)
    path = f"/api/orders/{placed['order_id']}/events"
    assert client.get(path, headers=make_user()).status_code == 404
    assert client.get(path).status_code == 401


def test_a_notification_reaches_a_viewer_at_once():
    state = {"status": "PLACED"}

    async def watch():
        events = live.follow("order", "t:1", lambda: (dict(state), state["status"] != "PLACED", None))
        first = await anext(events)
        state["status"] = "CANCELLED"
        live.notify("t:1")
        second = await asyncio.wait_for(anext(events), 2)  # well before the periodic reload
        return first, second, [e async for e in events]

    first, second, rest = asyncio.run(watch())
    assert "PLACED" in first and "CANCELLED" in second and rest == []


# --- usuals ---------------------------------------------------------------------------------------------


def test_usuals_come_from_own_orders_and_respect_todays_profile(client, make_user, mcp):
    auth = make_user()
    assert mcp(auth, "get_usuals") == (True, {"order_count": 0, "dishes": [], "restaurants": []})
    fav = find_dish(lambda d: d.price < 400 and "dairy" in d.allergens)
    other = find_dish(lambda d: d.price < 400 and d.restaurant_id != fav.restaurant_id)
    order(client, auth, fav.id, 2)
    order(client, auth, other.id)
    order(client, auth, fav.id, 2)
    cancelled = order(client, auth, other.id)
    client.post(f"/api/orders/{cancelled['order_id']}/cancel", headers=auth)
    ok, u = mcp(auth, "get_usuals")
    top = u["dishes"][0]
    assert ok and u["order_count"] == 3
    assert (top["dish_id"], top["times_ordered"], top["usual_quantity"]) == (fav.id, 2, 2)
    assert top["can_order_now"] is True and u["restaurants"][0]["id"] == fav.restaurant_id
    client.put("/api/me", headers=auth, json={"allergens": ["dairy"]})
    top = client.get("/api/usuals", headers=auth).json()["dishes"][0]
    assert top["can_order_now"] is False and "dairy" in top["problem"]
    assert client.get("/api/usuals", headers=make_user()).json()["dishes"] == []


# --- suggestions ----------------------------------------------------------------------------------------


@pytest.fixture
def weather(monkeypatch):
    """Set what the weather service answers. None makes it fail."""
    suggestions._weather_cache.clear()
    calls = []

    def _set(temp=None, code=0, rain=0.0):
        def fake_get(url, *, params, timeout, headers):
            calls.append((url, params))
            if temp is None:
                raise httpx.ConnectTimeout("down")
            now = {"temperature_2m": temp, "precipitation": rain, "weather_code": code}
            return httpx.Response(200, json={"current": now}, request=httpx.Request("GET", url))

        monkeypatch.setattr(suggestions.httpx, "get", fake_get)
        return calls

    yield _set
    suggestions._weather_cache.clear()


@pytest.mark.parametrize(
    ("answer", "condition"),
    [
        ({"temp": 38}, "hot"),
        ({"temp": 24, "code": 63}, "rainy"),
        ({"temp": 9}, "cold"),
        ({"temp": 25}, "mild"),
    ],
)
def test_weather_changes_the_picks(client, make_user, weather, answer, condition):
    weather(**answer)
    s = client.get("/api/suggestions", headers=make_user()).json()
    assert s["weather"]["condition"] == condition and s["time_of_day"] == "lunch"
    assert len(s["picks"]) == (2 if condition == "mild" else 3)


def test_picks_obey_the_profile_and_can_be_ordered(client, make_user, weather, mcp):
    weather(temp=38)
    auth = make_user(diet="jain", allergens=["dairy"], budget=300, city="Hyderabad")
    ok, s = mcp(auth, "get_suggestions")
    assert ok and s["picks"]
    for p in s["picks"]:
        assert p["price"] <= 300
        added = client.post(
            "/api/cart/items", headers=auth, json={"dish_id": p["dish_id"], "replace_cart": True}
        )
        assert added.status_code == 200, added.text


def test_weather_outage_is_harmless_cached_and_sends_no_address(client, make_user, weather):
    calls = weather(None)
    auth = make_user(locality="Koramangala")
    for _ in range(2):
        s = client.get("/api/suggestions", headers=auth).json()
        assert s["weather"] is None and s["picks"]
    assert len(calls) == 2  # each source once, although there were two requests
    centre = (12.9680, 77.5871)
    assert tuple(calls[0][1].values())[:2] == centre and tuple(calls[1][1].values()) == centre


def test_second_source_and_last_reading_are_used(client, make_user, weather, monkeypatch):
    """In production Open-Meteo answered 429: its limit is per IP address, and hosts share those."""

    def met_only(url, **_):
        request = httpx.Request("GET", url)
        if "open-meteo" in url:
            return httpx.Response(429, request=request)
        hour = {"summary": {"symbol_code": "lightrain"}, "details": {"precipitation_amount": 0.4}}
        now = {"instant": {"details": {"air_temperature": 23.6}}, "next_1_hours": hour}
        return httpx.Response(200, json={"properties": {"timeseries": [{"data": now}]}}, request=request)

    weather(None)
    monkeypatch.setattr(suggestions.httpx, "get", met_only)
    rainy = {"temperature_c": 24, "condition": "rainy"}
    assert suggestions.city_weather("Pune") == rainy
    weather(None)  # now both are down
    reading = suggestions._weather_cache["Pune"]
    reading.measured = reading.checked = reading.checked - suggestions.WEATHER_TTL_SECONDS - 1
    assert suggestions.city_weather("Pune") == rainy
    reading = suggestions._weather_cache["Pune"]
    reading.measured -= suggestions.STALE_SECONDS
    reading.checked -= suggestions.RETRY_SECONDS + 1
    assert suggestions.city_weather("Pune") is None


def test_time_of_day(client, make_user, weather, lunchtime):
    weather(temp=25)
    auth = make_user()
    for hour, slot in ((8, "breakfast"), (17, "snacks"), (20, "dinner"), (0, "late night")):
        lunchtime.move_to(datetime(2026, 12, 23, hour, 30, tzinfo=IST))
        assert client.get("/api/suggestions", headers=auth).json()["time_of_day"] == slot
