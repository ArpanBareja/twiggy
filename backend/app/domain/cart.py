"""The cart: one per user, one restaurant at a time."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.domain.catalog import ensure_deliverable, ensure_open, get_dish, get_restaurant, safe_alternatives
from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.eta import eta_minutes
from app.domain.guardrails import Constraints, check_dish
from app.domain.views import distance_km, restaurant_brief
from app.models import Cart, CartItem, User

DELIVERY_FEE = 0  # menu prices include taxes; delivery is free, so total == subtotal


def get_or_create_cart(db: Session, user: User) -> Cart:
    cart = db.scalar(
        select(Cart)
        .where(Cart.user_id == user.id)
        .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
    )
    if cart is None:
        cart = Cart(user_id=user.id, version=0)
        db.add(cart)
        db.flush()
    return cart


def user_constraints(user: User, *, diet_override: str | None = None, avoid_allergens=None) -> Constraints:
    return Constraints.build(
        user.diet, list(user.allergens or []), diet_override=diet_override, avoid_allergens=avoid_allergens
    )


def cart_view(db: Session, user: User, cart: Cart | None = None) -> dict[str, Any]:
    cart = cart or get_or_create_cart(db, user)
    settings = get_settings()
    items = []
    subtotal = 0
    max_prep = 0
    for it in cart.items:
        line = it.dish.price * it.quantity
        subtotal += line
        max_prep = max(max_prep, it.dish.prep_minutes)
        items.append(
            {
                "dish_id": it.dish_id,
                "name": it.dish.name,
                "price": it.dish.price,
                "quantity": it.quantity,
                "line_total": line,
                "veg_type": it.dish.veg_type,
                "spice_level": it.dish.spice_level,
                "allergens": list(it.dish.allergens),
            }
        )
    total = subtotal + (DELIVERY_FEE if items else 0)
    restaurant = cart.restaurant if items else None
    eta = eta_minutes(max_prep, distance_km(restaurant, user)) if restaurant else None
    budget = user.default_budget
    return {
        "restaurant": restaurant_brief(restaurant) if restaurant else None,
        "items": items,
        "item_count": sum(i["quantity"] for i in items),
        "subtotal": subtotal,
        "delivery_fee": DELIVERY_FEE if items else 0,
        "total": total,
        "eta_minutes": eta,
        "budget": {
            "limit": budget,
            "over_budget": bool(budget is not None and total > budget),
            "remaining": (budget - total) if budget is not None else None,
        },
        "high_value": total > settings.high_value_threshold,
        "version": cart.version,
    }


def _touch(cart: Cart) -> None:
    cart.version = (cart.version or 0) + 1


def _check_quantity(qty: int) -> None:
    limit = get_settings().max_item_quantity
    if qty < 1 or qty > limit:
        raise DomainError(
            "INVALID_QUANTITY",
            f"Quantity must be between 1 and {limit} per item. For larger orders, confirm a bulk order "
            "with the user and split it across items.",
            details={"max_per_item": limit},
        )


def add_item(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    replace_cart: bool = False,
    constraints: Constraints | None = None,
) -> dict[str, Any]:
    c = constraints or user_constraints(user)
    _check_quantity(quantity)
    dish = get_dish(db, dish_id)
    restaurant = get_restaurant(db, dish.restaurant_id)
    ensure_deliverable(restaurant, user)
    ensure_open(restaurant)

    violations = check_dish(dish, c)
    if violations:
        # Allergen conflicts take precedence: they are the more serious refusal.
        v = next((x for x in violations if x.code == "ALLERGEN_CONFLICT"), violations[0])
        raise DomainError(
            v.code,
            " ".join(x.message for x in violations) + " It was not added. Suggest one of the alternatives.",
            alternatives=safe_alternatives(restaurant, dish, c),
            details={"dish_id": dish.id, "applied_profile_filters": c.describe()},
        )

    cart = get_or_create_cart(db, user)
    if cart.items and cart.restaurant_id != restaurant.id:
        if not replace_cart:
            raise Conflict(
                "CART_RESTAURANT_MISMATCH",
                f"The cart has items from {cart.restaurant.name if cart.restaurant else cart.restaurant_id}. "
                "A cart can hold one restaurant at a time. Ask the user, then call again with "
                "replace_cart=true to empty the cart and start a new one.",
                details={"cart_restaurant_id": cart.restaurant_id, "dish_restaurant_id": restaurant.id},
            )
        cart.items.clear()
        db.flush()

    existing = next((it for it in cart.items if it.dish_id == dish.id), None)
    new_qty = (existing.quantity if existing else 0) + quantity
    _check_quantity(new_qty)
    if existing:
        existing.quantity = new_qty
    else:
        cart.items.append(CartItem(dish_id=dish.id, quantity=quantity, dish=dish))
    cart.restaurant_id = restaurant.id
    cart.restaurant = restaurant
    _touch(cart)
    db.commit()
    return cart_view(db, user, cart)


def update_item(db: Session, user: User, dish_id: str, quantity: int) -> dict[str, Any]:
    cart = get_or_create_cart(db, user)
    did = dish_id.strip().upper()
    item = next((it for it in cart.items if it.dish_id == did), None)
    if item is None:
        raise NotFound("ITEM_NOT_IN_CART", f"Dish {dish_id} is not in the cart.")
    if quantity == 0:
        cart.items.remove(item)
    else:
        _check_quantity(quantity)
        item.quantity = quantity
    if not cart.items:
        cart.restaurant_id = None
        cart.restaurant = None
    _touch(cart)
    db.commit()
    return cart_view(db, user, cart)


def clear_cart(db: Session, user: User, *, commit: bool = True) -> None:
    cart = get_or_create_cart(db, user)
    cart.items.clear()
    cart.restaurant_id = None
    cart.restaurant = None
    _touch(cart)
    if commit:
        db.commit()
