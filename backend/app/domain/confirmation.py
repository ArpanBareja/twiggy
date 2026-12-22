"""Order confirmation: preview -> (user says yes) -> place.

preview_order snapshots the cart and returns a confirmation id that is:
  * random (128 bits) and bound to the user,
  * bound to the exact cart via a hash (restaurant, items, quantities, address, total),
  * single-use and valid for a few minutes.

place_order only accepts such an id. That makes "order without the user seeing the exact cart"
impossible in code, for every client, including agents we do not control.
"""

import hashlib
import json
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import as_utc, utcnow
from app.domain import orders as orders_domain
from app.domain.cart import DELIVERY_FEE, cart_view, clear_cart, get_or_create_cart, user_constraints
from app.domain.catalog import ensure_deliverable, ensure_open, get_restaurant
from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.guardrails import check_dish
from app.domain.views import address_snapshot
from app.models import Order, OrderPreview, User


def _cart_hash(restaurant_id: str, items: list[tuple[str, int]], address: dict, total: int) -> str:
    payload = json.dumps(
        {"r": restaurant_id, "i": sorted(items), "a": address, "t": total},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _current_cart_hash(db: Session, user: User) -> tuple[str | None, dict[str, Any]]:
    view = cart_view(db, user)
    if not view["items"]:
        return None, view
    items = [(i["dish_id"], i["quantity"]) for i in view["items"]]
    return _cart_hash(view["restaurant"]["id"], items, address_snapshot(user), view["total"]), view


def _recheck_cart(db: Session, user: User) -> None:
    """Re-run every rule at preview and at place time. The profile may have changed since items were added."""
    cart = get_or_create_cart(db, user)
    if not cart.items:
        raise DomainError("CART_EMPTY", "The cart is empty. Add dishes before previewing an order.")
    restaurant = get_restaurant(db, cart.restaurant_id)
    ensure_deliverable(restaurant, user)
    ensure_open(restaurant)
    c = user_constraints(user)
    for it in cart.items:
        v = check_dish(it.dish, c)
        if v:
            raise DomainError(
                v[0].code,
                " ".join(x.message for x in v) + " Remove it from the cart before ordering.",
                details={"dish_id": it.dish_id},
            )


def preview_order(db: Session, user: User) -> dict[str, Any]:
    _recheck_cart(db, user)
    settings = get_settings()
    cart_hash, view = _current_cart_hash(db, user)
    assert cart_hash is not None
    total = view["total"]
    high_value = total > settings.high_value_threshold
    over_budget = user.default_budget is not None and total > user.default_budget
    now = utcnow()
    preview = OrderPreview(
        id="cnf_" + secrets.token_urlsafe(16),
        user_id=user.id,
        restaurant_id=view["restaurant"]["id"],
        cart_hash=cart_hash,
        items=[
            {k: i[k] for k in ("dish_id", "name", "price", "quantity", "line_total")} for i in view["items"]
        ],
        subtotal=view["subtotal"],
        delivery_fee=view["delivery_fee"],
        total=total,
        address=address_snapshot(user),
        eta_minutes=view["eta_minutes"],
        high_value=high_value,
        over_budget=over_budget,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.confirmation_ttl_minutes),
    )
    db.add(preview)
    db.commit()

    steps = ["Show this exact summary to the user and ask them to confirm."]
    if high_value:
        steps.append(
            f"The total is above Rs {settings.high_value_threshold}: the user must explicitly re-confirm "
            f"the amount (Rs {total}) before you pass acknowledge_high_value=true."
        )
    if over_budget:
        steps.append(
            f"The total is above the user's budget of Rs {user.default_budget}: tell them and pass "
            "acknowledge_over_budget=true only if they agree."
        )
    steps.append(
        "Call place_order with this confirmation_id only after the user says yes. "
        "Any change to the cart invalidates it; preview again."
    )
    return {
        "confirmation_id": preview.id,
        "expires_at": as_utc(preview.expires_at).isoformat(),
        "restaurant": view["restaurant"],
        "items": preview.items,
        "subtotal": preview.subtotal,
        "delivery_fee": preview.delivery_fee,
        "total": total,
        "eta_minutes": preview.eta_minutes,
        "delivery_address": preview.address,
        "flags": {"high_value": high_value, "over_budget": over_budget},
        "budget_limit": user.default_budget,
        "instructions_for_agent": " ".join(steps),
    }


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    *,
    acknowledge_high_value: bool = False,
    acknowledge_over_budget: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    preview = db.scalar(
        select(OrderPreview)
        .where(OrderPreview.id == confirmation_id.strip(), OrderPreview.user_id == user.id)
        .with_for_update()
    )
    if preview is None:
        # Same answer for "does not exist" and "belongs to someone else": no information leak.
        raise NotFound(
            "INVALID_CONFIRMATION",
            "Unknown confirmation_id. Call preview_order, show the summary to the user "
            "and use the id it returns.",
        )
    if preview.used_at is not None:
        existing = db.scalar(select(Order).where(Order.preview_id == preview.id))
        raise Conflict(
            "CONFIRMATION_ALREADY_USED",
            "This confirmation was already used to place an order. It cannot be used twice.",
            details={"order_id": existing.id if existing else None},
        )
    if as_utc(preview.expires_at) <= utcnow():
        raise DomainError(
            "CONFIRMATION_EXPIRED",
            "This confirmation has expired. Call preview_order again and re-confirm with the user.",
        )

    _recheck_cart(db, user)
    current_hash, _ = _current_cart_hash(db, user)
    if current_hash != preview.cart_hash:
        raise Conflict(
            "CART_CHANGED_SINCE_PREVIEW",
            "The cart or address changed after the preview. Call preview_order again and show the new "
            "summary to the user.",
        )
    if preview.high_value and not acknowledge_high_value:
        raise DomainError(
            "CONFIRMATION_REQUIRED_HIGH_VALUE",
            f"The total is Rs {preview.total}, above Rs {settings.high_value_threshold}. Ask the user to "
            "explicitly confirm this amount, then call again with acknowledge_high_value=true.",
            details={"total": preview.total},
        )
    if preview.over_budget and not acknowledge_over_budget:
        raise DomainError(
            "OVER_BUDGET_ACK_REQUIRED",
            f"The total Rs {preview.total} is above the user's budget of Rs {user.default_budget}. "
            "Ask the user, then call again with acknowledge_over_budget=true if they agree.",
            details={"total": preview.total, "budget": user.default_budget},
        )

    cart = get_or_create_cart(db, user)
    max_prep = max(it.dish.prep_minutes for it in cart.items)
    now = utcnow()
    order = Order(
        id=orders_domain.new_order_id(),
        user_id=user.id,
        restaurant_id=preview.restaurant_id,
        items=preview.items,
        subtotal=preview.subtotal,
        delivery_fee=preview.delivery_fee if preview.delivery_fee is not None else DELIVERY_FEE,
        total=preview.total,
        address=preview.address,
        eta_minutes=preview.eta_minutes,
        max_prep_minutes=max_prep,
        sim_speed=settings.sim_speed,
        preview_id=preview.id,
        placed_at=now,
    )
    preview.used_at = now
    db.add(order)
    clear_cart(db, user, commit=False)
    try:
        db.commit()
    except IntegrityError as exc:  # a concurrent call already used this preview
        db.rollback()
        raise Conflict(
            "CONFIRMATION_ALREADY_USED", "This confirmation was already used to place an order."
        ) from exc
    db.refresh(order)
    return orders_domain.order_view(order)
