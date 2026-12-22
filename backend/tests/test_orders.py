from datetime import timedelta


def err(r):
    return r.json()["error"]["code"]


def _cart(client, h, dish="D0001", qty=1):
    r = client.post("/api/cart/items", json={"dish_id": dish, "quantity": qty}, headers=h)
    assert r.status_code == 200, r.text


def _preview(client, h):
    r = client.post("/api/orders/preview", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- confirmation flow


def test_preview_then_place(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h)
    p = _preview(client, h)
    assert p["confirmation_id"].startswith("cnf_")
    assert p["total"] == 343 and p["flags"] == {"high_value": False, "over_budget": False}
    assert p["delivery_address"]["city"] == "Bengaluru"

    r = client.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=h)
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["order_id"].startswith("ORD-") and order["status"] == "PLACED"
    assert order["total"] == 343
    assert client.get("/api/cart", headers=h).json()["items"] == []  # cart emptied


def test_preview_empty_cart(client, make_user):
    r = client.post("/api/orders/preview", headers=make_user())
    assert err(r) == "CART_EMPTY"


def test_place_without_valid_confirmation(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h)
    r = client.post("/api/orders", json={"confirmation_id": "cnf_made_up"}, headers=h)
    assert r.status_code == 404 and err(r) == "INVALID_CONFIRMATION"


def test_confirmation_is_single_use(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h)
    cid = _preview(client, h)["confirmation_id"]
    first = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert first.status_code == 201
    _cart(client, h)  # even with an identical new cart, the old id stays used
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert r.status_code == 409 and err(r) == "CONFIRMATION_ALREADY_USED"
    assert r.json()["error"]["details"]["order_id"] == first.json()["order_id"]
    assert len(client.get("/api/orders", headers=h).json()["orders"]) == 1


def test_confirmation_expires(client, make_user, lunchtime):
    h = make_user(city="Bengaluru")
    _cart(client, h)
    cid = _preview(client, h)["confirmation_id"]
    lunchtime.shift(timedelta(minutes=6))
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert err(r) == "CONFIRMATION_EXPIRED"


def test_cart_change_invalidates_preview(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h)
    cid = _preview(client, h)["confirmation_id"]
    client.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=h)
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert r.status_code == 409 and err(r) == "CART_CHANGED_SINCE_PREVIEW"


def test_address_change_invalidates_preview(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h)
    cid = _preview(client, h)["confirmation_id"]
    client.put("/api/me", json={"locality": "Koramangala"}, headers=h)
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert err(r) == "CART_CHANGED_SINCE_PREVIEW"


def test_high_value_needs_explicit_ack(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h, qty=7)  # 7 x 343 = 2401
    p = _preview(client, h)
    assert p["flags"]["high_value"] is True
    assert "2401" in p["instructions_for_agent"]
    r = client.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=h)
    assert err(r) == "CONFIRMATION_REQUIRED_HIGH_VALUE"
    r = client.post(
        "/api/orders",
        json={"confirmation_id": p["confirmation_id"], "acknowledge_high_value": True},
        headers=h,
    )
    assert r.status_code == 201


def test_below_threshold_is_not_high_value(client, make_user):
    h = make_user(city="Bengaluru")
    _cart(client, h, qty=5)  # 1715
    assert _preview(client, h)["flags"]["high_value"] is False


def test_over_budget_needs_ack(client, make_user):
    h = make_user(city="Bengaluru", budget=300)
    _cart(client, h)
    p = _preview(client, h)
    assert p["flags"]["over_budget"] is True
    r = client.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=h)
    assert err(r) == "OVER_BUDGET_ACK_REQUIRED"
    r = client.post(
        "/api/orders",
        json={"confirmation_id": p["confirmation_id"], "acknowledge_over_budget": True},
        headers=h,
    )
    assert r.status_code == 201


def test_profile_change_after_adding_is_caught_at_preview(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    _cart(client, h, dish="D0002")  # chicken
    client.put("/api/me", json={"diet": "veg"}, headers=h)
    assert err(client.post("/api/orders/preview", headers=h)) == "DIET_VIOLATION"


def test_restaurant_closing_after_preview_blocks_place(client, make_user, lunchtime):
    from datetime import datetime

    from app.domain.hours import IST

    h = make_user(city="Bengaluru")
    lunchtime.move_to(datetime(2026, 12, 23, 22, 58, tzinfo=IST))
    _cart(client, h)
    cid = _preview(client, h)["confirmation_id"]
    lunchtime.move_to(datetime(2026, 12, 23, 23, 1, tzinfo=IST))
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert err(r) == "RESTAURANT_CLOSED"


# ---------------------------------------------------------------- isolation


def test_users_cannot_see_each_other(client, make_user):
    a, b = make_user(city="Bengaluru"), make_user(city="Bengaluru")
    _cart(client, a)
    cid = _preview(client, a)["confirmation_id"]

    # B cannot use A's confirmation, even with a matching cart.
    _cart(client, b)
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=b)
    assert r.status_code == 404 and err(r) == "INVALID_CONFIRMATION"

    order_id = client.post("/api/orders", json={"confirmation_id": cid}, headers=a).json()["order_id"]
    assert client.get(f"/api/orders/{order_id}", headers=b).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=b).status_code == 404
    assert client.get("/api/orders", headers=b).json()["orders"] == []
    assert client.get("/api/cart", headers=b).json()["items"][0]["dish_id"] == "D0001"  # B's own cart


# ---------------------------------------------------------------- lifecycle


def _place(client, h, qty=1):
    _cart(client, h, qty=qty)
    cid = _preview(client, h)["confirmation_id"]
    return client.post("/api/orders", json={"confirmation_id": cid}, headers=h).json()


def test_status_progresses_with_time(client, make_user, lunchtime):
    h = make_user(city="Bengaluru")
    order = _place(client, h)
    oid = order["order_id"]
    seen = []
    # D0001 has 10 min prep: ACCEPTED at 1, PREPARING at 2, OUT_FOR_DELIVERY at 12, DELIVERED at the ETA.
    for shift_minutes in (0, 1.5, 1.5, 9.5, 60):
        lunchtime.shift(timedelta(minutes=shift_minutes))
        seen.append(client.get(f"/api/orders/{oid}", headers=h).json()["status"])
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    final = client.get("/api/orders/latest", headers=h).json()
    assert final["eta_remaining_minutes"] == 0
    assert all(step["reached"] for step in final["timeline"])


def test_cancel_rules(client, make_user, lunchtime):
    h = make_user(city="Bengaluru")
    oid = _place(client, h)["order_id"]
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    lunchtime.shift(timedelta(hours=1))
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "CANCELLED"  # stays cancelled

    oid2 = _place(client, h)["order_id"]
    lunchtime.shift(timedelta(minutes=5))  # PREPARING
    r = client.post(f"/api/orders/{oid2}/cancel", headers=h)
    assert err(r) == "CANNOT_CANCEL"
    assert r.json()["error"]["details"]["status"] == "PREPARING"
