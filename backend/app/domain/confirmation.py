"""Order confirmation: preview -> (user says yes) -> place.

preview_order snapshots the cart and returns a confirmation id that is:
  * random (128 bits) and bound to the user,
  * bound to the exact cart via a hash (restaurant, items, quantities, who eats what, address, total),
  * single-use and valid for a few minutes.

place_order only accepts such an id. That makes "order without the user seeing the exact cart"
impossible in code, for every client, including agents we do not control.
"""

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import as_utc, utcnow
from app.domain import groups
from app.domain import orders as orders_domain
from app.domain.cart import DELIVERY_FEE, clear_cart, get_or_create_cart, user_constraints
from app.domain.catalog import ensure_deliverable, ensure_open, get_restaurant
from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.eta import eta_minutes
from app.domain.guardrails import check_dish
from app.domain.views import address_snapshot, distance_km, restaurant_brief
from app.live import notify
from app.models import Dish, GroupCart, GroupPreview, Order, OrderPreview, Restaurant, User


@dataclass
class Basket:
    """What is about to be ordered: the user's own cart, or a group cart the user hosts."""

    restaurant: Restaurant
    lines: list[dict[str, Any]]
    max_prep: int
    group: GroupCart | None = None

    @property
    def total(self) -> int:
        return sum(i["line_total"] for i in self.lines) + DELIVERY_FEE

    def fingerprint(self, user: User) -> str:
        """Changes whenever anything the user was shown changes."""
        payload = {
            "r": self.restaurant.id,
            "i": sorted([i["dish_id"], i["quantity"], i.get("for", "")] for i in self.lines),
            "a": address_snapshot(user),
            "t": self.total,
        }
        if self.group is not None:
            payload["g"] = self.group.id
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()


def _line(dish: Dish, quantity: int, eater: str | None = None) -> dict[str, Any]:
    line = {
        "dish_id": dish.id,
        "name": dish.name,
        "price": dish.price,
        "quantity": quantity,
        "line_total": dish.price * quantity,
    }
    return line if eater is None else {**line, "for": eater}


def _own_basket(db: Session, user: User) -> Basket:
    """The user's cart, with every rule checked again: the profile may have changed since items were added."""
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
    return Basket(
        restaurant=restaurant,
        lines=[_line(it.dish, it.quantity) for it in cart.items],
        max_prep=max(it.dish.prep_minutes for it in cart.items),
    )


def _group_basket(group: GroupCart) -> Basket:
    groups.recheck(group)  # each dish against the person who eats it
    eaten = [(m, i) for m in group.members for i in m.items]
    return Basket(
        restaurant=group.restaurant,
        lines=[_line(i.dish, i.quantity, None if m.is_host else m.name) for m, i in eaten],
        max_prep=max(i.dish.prep_minutes for _, i in eaten),
        group=group,
    )


def preview_order(db: Session, user: User) -> dict[str, Any]:
    return _preview(db, user, _own_basket(db, user))


def preview_group_order(db: Session, host: User, code: str) -> dict[str, Any]:
    return _preview(db, host, _group_basket(groups.host_group(db, host, code)))


def _preview(db: Session, user: User, basket: Basket) -> dict[str, Any]:
    settings = get_settings()
    total = basket.total
    high_value = total > settings.high_value_threshold
    over_budget = user.default_budget is not None and total > user.default_budget
    now = utcnow()
    preview = OrderPreview(
        id="cnf_" + secrets.token_urlsafe(16),
        user_id=user.id,
        restaurant_id=basket.restaurant.id,
        cart_hash=basket.fingerprint(user),
        items=basket.lines,
        subtotal=total - DELIVERY_FEE,
        delivery_fee=DELIVERY_FEE,
        total=total,
        address=address_snapshot(user),
        eta_minutes=eta_minutes(basket.max_prep, distance_km(basket.restaurant, user)),
        high_value=high_value,
        over_budget=over_budget,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.confirmation_ttl_minutes),
    )
    db.add(preview)
    if basket.group is not None:
        db.flush()
        db.add(GroupPreview(preview_id=preview.id, group_id=basket.group.id))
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
        "restaurant": restaurant_brief(basket.restaurant),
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

    made_from = db.get(GroupPreview, preview.id)
    basket = (
        _own_basket(db, user)
        if made_from is None
        else _group_basket(groups.group_by_id(db, made_from.group_id))
    )
    if basket.fingerprint(user) != preview.cart_hash:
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

    now = utcnow()
    order = Order(
        id=orders_domain.new_order_id(),
        user_id=user.id,
        restaurant_id=preview.restaurant_id,
        items=preview.items,
        subtotal=preview.subtotal,
        delivery_fee=preview.delivery_fee,
        total=preview.total,
        address=preview.address,
        eta_minutes=preview.eta_minutes,
        max_prep_minutes=basket.max_prep,
        sim_speed=settings.sim_speed,
        preview_id=preview.id,
        placed_at=now,
    )
    preview.used_at = now
    db.add(order)
    try:
        if basket.group is None:
            clear_cart(db, user, commit=False)
        else:
            db.flush()
            basket.group.status = "ORDERED"
            basket.group.order_id = order.id
        db.commit()
    except IntegrityError as exc:  # a concurrent call already used this preview
        db.rollback()
        raise Conflict(
            "CONFIRMATION_ALREADY_USED", "This confirmation was already used to place an order."
        ) from exc
    db.refresh(order)
    if basket.group is not None:
        notify(groups.topic(basket.group.code))
    return orders_domain.order_view(order)
