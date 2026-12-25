"""What the user usually orders, worked out from their own past orders. Nothing extra is stored."""

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.domain.cart import user_constraints
from app.domain.guardrails import incompatible_reason
from app.domain.hours import is_open_now
from app.domain.views import restaurant_brief
from app.models import Dish, Order, User

HISTORY = 50


def _why_not(dish: Dish, user: User) -> str | None:
    """A past favourite may no longer be orderable: the profile, the city or the restaurant changed."""
    r = dish.restaurant
    if reason := incompatible_reason(dish, user_constraints(user)):
        return reason
    if r.city != user.city:
        return f"{r.name} does not deliver to {user.city}."
    if not is_open_now(r.is_open, r.open_hours):
        return f"{r.name} is closed right now."
    return None


def get_usuals(db: Session, user: User, limit: int = 3) -> dict[str, Any]:
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == user.id, Order.cancelled_at.is_(None))
            .order_by(Order.placed_at.desc())
            .limit(HISTORY)
            .options(selectinload(Order.restaurant))
        )
    )
    times: Counter[str] = Counter()
    last_quantity: dict[str, int] = {}
    for o in orders:  # newest first, so ties go to the more recent dish
        # In a group order, lines marked "for" are what friends ate.
        for line in (i for i in o.items if not i.get("for")):
            times[line["dish_id"]] += 1
            last_quantity.setdefault(line["dish_id"], line["quantity"])

    top = [dish_id for dish_id, _ in times.most_common(limit)]
    found = {
        d.id: d
        for d in db.scalars(select(Dish).where(Dish.id.in_(top)).options(selectinload(Dish.restaurant)))
    }
    dishes = []
    for dish in (found[i] for i in top if i in found):
        problem = _why_not(dish, user)
        dishes.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "price": dish.price,
                "restaurant": restaurant_brief(dish.restaurant),
                "times_ordered": times[dish.id],
                "usual_quantity": last_quantity[dish.id],
                "can_order_now": problem is None,
                "problem": problem,
            }
        )
    places = Counter(o.restaurant_id for o in orders)
    by_id = {o.restaurant_id: o.restaurant for o in orders}
    return {
        "order_count": len(orders),
        "dishes": dishes,
        "restaurants": [
            {**restaurant_brief(by_id[rid]), "times_ordered": n} for rid, n in places.most_common(limit)
        ],
    }
