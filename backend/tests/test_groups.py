"""Group orders: each person's own rules, who may change what, privacy, and the confirmation."""

import json

import pytest

from app.db import SessionLocal
from app.models import Dish, Restaurant


@pytest.fixture
def place():
    """An open Bengaluru restaurant with a veg dish, a non-veg dish and a dish that contains dairy."""
    with SessionLocal() as db:
        for r in db.query(Restaurant).filter_by(city="Bengaluru", is_open=True).order_by(Restaurant.id):
            veg = next((d for d in r.dishes if d.veg_type == "veg" and not d.allergens), None)
            meat = next((d for d in r.dishes if d.veg_type == "nonveg"), None)
            dairy = next((d for d in r.dishes if d.veg_type == "veg" and "dairy" in d.allergens), None)
            if veg and meat and dairy:
                return {"id": r.id, "veg": veg, "meat": meat, "dairy": dairy}
    raise AssertionError("no suitable restaurant")


@pytest.fixture
def group(client, make_user, place):
    host = make_user(diet="veg", name="Asha Rao")
    g = client.post("/api/groups", headers=host, json={"restaurant_id": place["id"]})
    assert g.status_code == 201, g.text
    return host, g.json()["code"]


def join(client, code, name, **profile):
    r = client.post(f"/api/groups/{code}/join", json={"name": name, **profile})
    assert r.status_code == 201, r.text
    return {"X-Group-Token": r.json()["token"]}


def put(client, code, who, dish: Dish, quantity=1):
    return client.put(f"/api/groups/{code}/items/{dish.id}", headers=who, json={"quantity": quantity})


def test_each_person_is_checked_against_their_own_profile(client, group, place):
    host, code = group
    ravi = join(client, code, "Ravi")
    meera = join(client, code, "Meera", diet="veg", allergens=["milk"])

    assert put(client, code, ravi, place["meat"]).status_code == 200
    refused = put(client, code, host, place["meat"])  # the host is vegetarian
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "DIET_VIOLATION"
    refused = put(client, code, meera, place["dairy"])
    assert refused.json()["error"]["code"] == "ALLERGEN_CONFLICT"
    assert all("dairy" not in a["allergens"] for a in refused.json()["error"]["alternatives"])
    menu = client.get(f"/api/groups/{code}/menu", headers=meera).json()
    assert menu["dishes"] and all("dairy" not in d["allergens"] for d in menu["dishes"])

    # The veg host can order the friend's non-veg dish, because the host is not the one eating it.
    p = client.post(f"/api/groups/{code}/preview", headers=host)
    assert p.status_code == 200, p.text
    assert [i.get("for") for i in p.json()["items"]] == ["Ravi"]
    order = client.post("/api/orders", headers=host, json={"confirmation_id": p.json()["confirmation_id"]})
    assert order.status_code == 201 and order.json()["total"] == place["meat"].price
    seen = client.get(f"/api/groups/{code}", headers=ravi).json()
    assert seen["status"] == "ORDERED" and seen["order"]["status"] == "PLACED"
    # A friend's dish does not become one of the host's usuals.
    assert client.get("/api/usuals", headers=host).json()["dishes"] == []


def test_any_change_after_the_preview_voids_it(client, group, place):
    host, code = group
    ravi = join(client, code, "Ravi")
    put(client, code, ravi, place["veg"])
    p = client.post(f"/api/groups/{code}/preview", headers=host).json()
    put(client, code, ravi, place["veg"], 2)
    r = client.post("/api/orders", headers=host, json={"confirmation_id": p["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CART_CHANGED_SINCE_PREVIEW"
    assert client.get("/api/orders", headers=host).json()["orders"] == []


def test_a_diet_change_by_the_host_is_caught_at_place_time(client, group, place):
    host, code = group
    put(client, code, host, place["dairy"])
    p = client.post(f"/api/groups/{code}/preview", headers=host).json()
    client.put("/api/me", headers=host, json={"allergens": ["dairy"]})
    r = client.post("/api/orders", headers=host, json={"confirmation_id": p["confirmation_id"]})
    assert r.json()["error"]["code"] == "ALLERGEN_CONFLICT"


def test_high_value_rule_and_own_cart_are_kept(client, group, place):
    host, code = group
    client.post("/api/cart/items", headers=host, json={"dish_id": place["veg"].id})
    ravi = join(client, code, "Ravi")
    quantity = 2000 // place["meat"].price + 1
    put(client, code, ravi, place["meat"], quantity)
    p = client.post(f"/api/groups/{code}/preview", headers=host).json()
    assert p["flags"]["high_value"] is True
    body = {"confirmation_id": p["confirmation_id"]}
    r = client.post("/api/orders", headers=host, json=body)
    assert r.json()["error"]["code"] == "CONFIRMATION_REQUIRED_HIGH_VALUE"
    r = client.post("/api/orders", headers=host, json={**body, "acknowledge_high_value": True})
    assert r.status_code == 201
    again = client.post("/api/orders", headers=host, json={**body, "acknowledge_high_value": True})
    assert again.json()["error"]["code"] == "CONFIRMATION_ALREADY_USED"
    assert client.get("/api/cart", headers=host).json()["item_count"] == 1
    assert put(client, code, ravi, place["veg"]).json()["error"]["code"] == "GROUP_CLOSED"


def test_only_the_host_orders_and_guests_edit_only_their_own(client, group, place, make_user):
    host, code = group
    ravi, sam = join(client, code, "Ravi"), join(client, code, "Sam")
    put(client, code, ravi, place["veg"], 2)
    after = put(client, code, sam, place["veg"], 0).json()  # Sam removing the dish leaves Ravi's
    assert [i["quantity"] for i in after["items"]] == [2]
    stranger = make_user()
    for call in (client.post, client.delete):
        path = f"/api/groups/{code}" + ("/preview" if call == client.post else "")
        assert call(path, headers=stranger).status_code == 403
        assert call(path, headers=ravi).status_code == 401
    assert put(client, code, {}, place["veg"]).status_code == 401
    assert put(client, code, {"X-Group-Token": "grp_wrong"}, place["veg"]).status_code == 401
    # Another user's confirmation id is useless.
    p = client.post(f"/api/groups/{code}/preview", headers=host).json()
    r = client.post("/api/orders", headers=stranger, json={"confirmation_id": p["confirmation_id"]})
    assert r.status_code == 404


def test_guests_never_see_the_address_or_other_peoples_health_data(client, make_user, place):
    host = make_user(diet="veg", locality="Koramangala", allergens=["shellfish"])
    code = client.post("/api/groups", headers=host, json={"restaurant_id": place["id"]}).json()["code"]
    ravi = join(client, code, "Ravi", allergens=["peanut"])
    sam = join(client, code, "Sam")
    seen = json.dumps(client.get(f"/api/groups/{code}", headers=sam).json())
    seen += json.dumps(client.get(f"/api/groups/{code}/menu", headers=sam).json()["restaurant"])
    for secret in ("Koramangala", "peanut", "shellfish", "distance", "lat", ravi["X-Group-Token"]):
        assert secret not in seen


def test_joining_and_closing(client, group, place, make_user):
    host, code = group
    join(client, code, "Ravi")
    dup = client.post(f"/api/groups/{code}/join", json={"name": " ravi "})
    assert dup.json()["error"]["code"] == "NAME_TAKEN"
    assert client.post(f"/api/groups/{code}/join", json={"name": "   "}).status_code == 422
    assert client.post(f"/api/groups/{code}/join", json={"name": "X", "diet": "keto"}).status_code == 422
    assert client.get("/api/groups/nope").status_code == 404
    second = client.post("/api/groups", headers=host, json={"restaurant_id": place["id"]})
    assert second.json()["error"]["code"] == "GROUP_ALREADY_OPEN"
    assert client.get("/api/groups/current", headers=host).json()["group"]["code"] == code
    empty = client.post(f"/api/groups/{code}/preview", headers=host)
    assert empty.json()["error"]["code"] == "CART_EMPTY"
    assert client.delete(f"/api/groups/{code}", headers=host).status_code == 204
    assert client.get("/api/groups/current", headers=host).json()["group"] is None
    late = client.post(f"/api/groups/{code}/join", json={"name": "Late"})
    assert late.json()["error"]["code"] == "GROUP_CLOSED"
    # The live view of a closed group sends the last state and ends.
    assert '"status": "CANCELLED"' in client.get(f"/api/groups/{code}/events").text


def test_closed_and_far_restaurants_cannot_host_a_group(client, make_user):
    host = make_user()
    closed = client.post("/api/groups", headers=host, json={"restaurant_id": "R013"})
    assert closed.json()["error"]["code"] == "RESTAURANT_CLOSED"
    far = client.post("/api/groups", headers=host, json={"restaurant_id": "R007"}).status_code
    other_city = client.post("/api/groups", headers=make_user(city="Pune"), json={"restaurant_id": "R007"})
    assert far == 201 and other_city.json()["error"]["code"] == "NOT_DELIVERABLE"
