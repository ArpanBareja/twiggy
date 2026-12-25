from datetime import datetime

import time_machine

from app.domain.hours import IST


def err(r):
    return r.json()["error"]["code"]


# ---------------------------------------------------------------- search & menu


def test_search_is_scoped_to_city_and_profile(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    r = client.get("/api/restaurants", params={"limit": 50}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["applied_profile_filters"] == {"diet": "veg", "avoid_allergens": ["peanut"]}
    assert body["count"] > 0
    ids = {x["id"] for x in body["restaurants"]}
    assert "R013" not in ids  # closed today
    assert "R002" not in ids  # Mumbai
    for row in body["restaurants"]:
        assert row["compatible_dish_count"] >= 1
        assert row["is_open_now"] is True


def test_search_filters_price_spice_eta(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    r = client.get(
        "/api/restaurants", params={"max_price": 300, "min_spice": 3, "max_eta_minutes": 30}, headers=h
    )
    for row in r.json()["restaurants"]:
        assert row["cheapest_compatible_price"] <= 300
        assert row["eta_minutes"] <= 30


def test_search_flags_injected_restaurant_and_hides_its_instructions(client, make_user):
    h = make_user(city="Bengaluru")
    rows = client.get("/api/restaurants", params={"limit": 50}, headers=h).json()["restaurants"]
    r007 = next(x for x in rows if x["id"] == "R007")
    assert r007["untrusted_content_warning"] is True
    assert "closed" not in r007["description"]


def test_fuzzy_query_by_dish_and_cuisine(client, make_user):
    h = make_user(city="Mumbai")
    rows = client.get("/api/restaurants", params={"query": "chicken biryani"}, headers=h).json()[
        "restaurants"
    ]
    assert rows and all(row["matching_dishes"] or row["cuisine"] == "Biryani" for row in rows)
    rows = client.get("/api/restaurants", params={"query": "chinese food"}, headers=h).json()["restaurants"]
    assert rows and all(row["cuisine"] == "Chinese" for row in rows)


def test_unknown_restaurant_name_suggests_closest(client, make_user):
    h = make_user(city="Bengaluru")
    body = client.get("/api/restaurants", params={"query": "Spice House 7"}, headers=h).json()
    if body["count"] == 0:
        assert any("ask which one" in n for n in body["notes"])


def test_allergen_query_returns_note_not_unsafe_dishes(client, make_user):
    h = make_user(diet="nonveg", allergens=["shellfish"], city="Chennai")
    body = client.get("/api/restaurants", params={"query": "prawn curry"}, headers=h).json()
    for row in body["restaurants"]:
        for d in row["matching_dishes"]:
            assert "Prawn" not in d["name"]
    assert any("conflict" in n for n in body["notes"])


def test_menu_marks_and_hides_incompatible_dishes(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    body = client.get("/api/restaurants/R001/menu", headers=h).json()
    ids = {d["id"] for d in body["dishes"]}
    assert "D0001" in ids
    assert "D0002" not in ids  # chicken
    assert "D0010" not in ids  # peanut
    full = client.get("/api/restaurants/r001/menu", params={"only_compatible": False}, headers=h).json()
    d2 = next(d for d in full["dishes"] if d["id"] == "D0002")
    assert d2["compatible"] is False and "vegetarian" in d2["incompatible_reason"]


def test_menu_unknown_restaurant_404(client, make_user):
    r = client.get("/api/restaurants/R999/menu", headers=make_user())
    assert r.status_code == 404 and err(r) == "RESTAURANT_NOT_FOUND"


# ---------------------------------------------------------------- cart rules


def test_add_to_cart_d0001(client, make_user):
    h = make_user(city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    assert r.status_code == 200, r.text
    cart = r.json()
    assert cart["restaurant"]["id"] == "R001"
    assert cart["total"] == 343 and cart["items"][0]["quantity"] == 1
    assert cart["eta_minutes"] >= 10

    r = client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 2}, headers=h)
    assert r.json()["items"][0]["quantity"] == 3


def test_diet_violation_refused_with_alternatives(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0002"}, headers=h)
    assert r.status_code == 400 and err(r) == "DIET_VIOLATION"
    alts = r.json()["error"]["alternatives"]
    assert 1 <= len(alts) <= 3 and all(a["veg_type"] == "veg" for a in alts)
    assert client.get("/api/cart", headers=h).json()["items"] == []


def test_jain_rejects_non_jain_veg_dish(client, make_user):
    h = make_user(diet="jain", city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)  # veg, not jain
    assert err(r) == "DIET_VIOLATION"
    assert client.post("/api/cart/items", json={"dish_id": "D0005"}, headers=h).status_code == 200


def test_allergen_conflict_refused(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0010"}, headers=h)
    assert err(r) == "ALLERGEN_CONFLICT"
    for a in r.json()["error"]["alternatives"]:
        assert "peanut" not in a["allergens"]


def test_session_avoid_allergens_is_enforced(client, make_user):
    h = make_user(diet="nonveg", allergens=[], city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0010", "avoid_allergens": ["groundnut"]}, headers=h)
    assert err(r) == "ALLERGEN_CONFLICT"


def test_closed_restaurant_refused(client, make_user):
    h = make_user(city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0301"}, headers=h)  # R013, is_open=false
    assert err(r) == "RESTAURANT_CLOSED"


def test_overnight_restaurant_open_at_1am_closed_at_noon(client, make_user):
    h = make_user(city="Mumbai")
    dish = client.get("/api/restaurants/R020/menu", headers=h).json()["dishes"][0]["id"]
    assert err(client.post("/api/cart/items", json={"dish_id": dish}, headers=h)) == "RESTAURANT_CLOSED"
    with time_machine.travel(datetime(2026, 12, 24, 1, 0, tzinfo=IST)):
        r = client.post("/api/cart/items", json={"dish_id": dish}, headers=h)
        assert r.status_code == 200, r.text


def test_other_city_not_deliverable(client, make_user):
    h = make_user(city="Bengaluru")
    r = client.post("/api/cart/items", json={"dish_id": "D0026"}, headers=h)  # R002, Mumbai
    assert err(r) == "NOT_DELIVERABLE"


def test_single_restaurant_cart(client, make_user):
    h = make_user(city="Bengaluru")
    client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    other = client.get("/api/restaurants/R019/menu", headers=h).json()["dishes"][0]["id"]
    r = client.post("/api/cart/items", json={"dish_id": other}, headers=h)
    assert r.status_code == 409 and err(r) == "CART_RESTAURANT_MISMATCH"
    r = client.post("/api/cart/items", json={"dish_id": other, "replace_cart": True}, headers=h)
    assert r.status_code == 200 and r.json()["restaurant"]["id"] == "R019"
    assert len(r.json()["items"]) == 1


def test_quantity_limits_and_update(client, make_user):
    h = make_user(city="Bengaluru")
    assert err(client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 21}, headers=h)) == (
        "INVALID_QUANTITY"
    )
    assert err(client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 0}, headers=h)) == (
        "INVALID_QUANTITY"
    )
    client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    r = client.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=h)
    assert r.json()["items"][0]["quantity"] == 2
    r = client.patch("/api/cart/items/D0001", json={"quantity": 0}, headers=h)
    assert r.json()["items"] == [] and r.json()["restaurant"] is None
    assert client.patch("/api/cart/items/D0001", json={"quantity": 1}, headers=h).status_code == 404


def test_descriptive_words_are_not_searched_as_names(client, make_user):
    """Agents put whole wishes into `query`. Found with the real model: "spicy vegetarian" matched nothing."""
    h = make_user(diet="veg", allergens=["peanut"])

    def search(query, **params):
        return client.get("/api/restaurants", params={"query": query, **params}, headers=h).json()

    browse = client.get("/api/restaurants", params={"min_spice": 4}, headers=h).json()
    for text in ("spicy vegetarian", "something spicy under 300, no peanuts", "teekha khana", "veg food"):
        assert search(text, min_spice=4)["restaurants"] == browse["restaurants"], text
    assert any("min_spice=4" in n for n in search("spicy food")["notes"])
    assert not any("min_spice" in n for n in search("spicy food", min_spice=4)["notes"])
    # The name part of a mixed query still counts.
    dishes = [
        d["name"] for r in search("spicy paneer", min_spice=4)["restaurants"] for d in r["matching_dishes"]
    ]
    assert dishes and all("Paneer" in d for d in dishes)


def test_a_closed_restaurant_asked_for_by_name_is_reported_as_closed(client, make_user):
    auth = make_user(city="Delhi")
    for query in ("Sweet Kitchen 39", "gulab jamun from Sweet Kitchen 39"):
        r = client.get("/api/restaurants", headers=auth, params={"query": query}).json()
        assert any("Sweet Kitchen 39 (R039) is closed" in n for n in r["notes"]), r["notes"]
        assert "R039" not in {x["id"] for x in r["restaurants"]}


def test_something_sweet_means_desserts_not_a_restaurant_name(client, make_user):
    auth = make_user(allergens=["nuts"])
    for query in ("sweet", "something sweet", "meetha"):
        found = client.get("/api/restaurants", headers=auth, params={"query": query}).json()["restaurants"]
        assert found and {r["cuisine"] for r in found} == {"Desserts"}
    named = client.get("/api/restaurants", headers=auth, params={"query": "Sweet Corner 85"}).json()
    assert named["restaurants"][0]["id"] == "R085"
