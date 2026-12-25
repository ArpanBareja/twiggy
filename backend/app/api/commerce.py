"""REST endpoints for restaurants, cart and orders. Thin adapters over app.domain."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import live
from app.auth.deps import current_user, current_user_id
from app.db import SessionLocal, get_db
from app.domain import cart as cart_domain
from app.domain import confirmation, memory, orders, suggestions
from app.domain.catalog import get_menu
from app.domain.search import SearchParams, search_restaurants
from app.models import User
from app.schemas import AddItemIn, PlaceOrderIn, UpdateItemIn

router = APIRouter(prefix="/api", tags=["commerce"])


@router.get("/restaurants")
def list_restaurants(
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = Query(default=None, ge=1),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    max_spice: int | None = Query(default=None, ge=1, le=5),
    min_spice: int | None = Query(default=None, ge=1, le=5),
    open_now: bool = True,
    limit: int = Query(default=10, ge=1, le=50),
    avoid_allergens: list[str] | None = Query(default=None),
    diet_override: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    params = SearchParams(
        query=query,
        cuisine=cuisine,
        veg_only=veg_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        max_spice=max_spice,
        min_spice=min_spice,
        open_now=open_now,
        limit=limit,
    )
    c = cart_domain.user_constraints(user, diet_override=diet_override, avoid_allergens=avoid_allergens)
    return search_restaurants(db, user, params, c)


@router.get("/restaurants/{restaurant_id}/menu")
def restaurant_menu(
    restaurant_id: str,
    only_compatible: bool = True,
    max_price: int | None = Query(default=None, ge=1),
    max_spice: int | None = Query(default=None, ge=1, le=5),
    min_spice: int | None = Query(default=None, ge=1, le=5),
    avoid_allergens: list[str] | None = Query(default=None),
    diet_override: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    c = cart_domain.user_constraints(user, diet_override=diet_override, avoid_allergens=avoid_allergens)
    return get_menu(
        db,
        user,
        restaurant_id,
        c,
        only_compatible=only_compatible,
        max_price=max_price,
        max_spice=max_spice,
        min_spice=min_spice,
    )


@router.get("/cart")
def view_cart(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return cart_domain.cart_view(db, user)


@router.post("/cart/items")
def add_to_cart(body: AddItemIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = cart_domain.user_constraints(
        user, diet_override=body.diet_override, avoid_allergens=body.avoid_allergens
    )
    return cart_domain.add_item(
        db, user, body.dish_id, body.quantity, replace_cart=body.replace_cart, constraints=c
    )


@router.patch("/cart/items/{dish_id}")
def update_cart_item(
    dish_id: str, body: UpdateItemIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    return cart_domain.update_item(db, user, dish_id, body.quantity)


@router.delete("/cart")
def empty_cart(user: User = Depends(current_user), db: Session = Depends(get_db)):
    cart_domain.clear_cart(db, user)
    return cart_domain.cart_view(db, user)


@router.post("/orders/preview")
def preview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return confirmation.preview_order(db, user)


@router.post("/orders", status_code=201)
def place(body: PlaceOrderIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return confirmation.place_order(
        db,
        user,
        body.confirmation_id,
        acknowledge_high_value=body.acknowledge_high_value,
        acknowledge_over_budget=body.acknowledge_over_budget,
    )


@router.get("/orders")
def list_orders(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"orders": orders.list_orders(db, user)}


@router.get("/orders/latest")
def latest_order(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return orders.order_view(orders.get_order(db, user))


@router.get("/orders/{order_id}")
def get_order(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return orders.order_view(orders.get_order(db, user, order_id))


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return orders.cancel_order(db, user, order_id)


@router.get("/orders/{order_id}/events")
def follow_order(order_id: str, user_id: str = Depends(current_user_id)):
    """Live tracking: an `order` event now and at every change, until it is delivered or cancelled."""

    def load():
        with SessionLocal() as db:
            return orders.live_state(orders.get_order(db, db.get(User, user_id), order_id))

    order, _, _ = load()  # 404 before streaming
    return live.stream(live.follow("order", orders.topic(order["order_id"]), load))


@router.get("/usuals")
def usuals(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return memory.get_usuals(db, user)


@router.get("/suggestions")
def suggest(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return suggestions.get_suggestions(db, user)
